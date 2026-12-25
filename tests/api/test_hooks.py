"""Tests for webhooks: only the right address works, and a sender can't do harm."""

import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.api.app import create_app
from grove.api.hooks import MAX_BODY_BYTES, HideHookTokens
from grove.core.database import HookEvent
from grove.memory import schedules as schedules_module
from grove.memory.conversations import ConversationStore
from grove.memory.schedules import MAX_EVENT_LENGTH, ScheduleService
from tests.fakes import TEST_CLOCK


class SavingInbox:
    """An event inbox without Redis."""

    def __init__(self, schedules: ScheduleService) -> None:
        """Save with the real service."""
        self.receive = schedules.receive_event


@pytest.fixture
def schedules(database_session_factory: async_sessionmaker[AsyncSession]) -> ScheduleService:
    """The schedule service on the test database."""
    return ScheduleService(database_session_factory, TEST_CLOCK)


@pytest.fixture
async def client(schedules: ScheduleService) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client, not signed in, like any other program."""
    app = create_app()
    app.state.event_inbox = SavingInbox(schedules)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def hook(
    schedules: ScheduleService, database_session_factory: async_sessionmaker[AsyncSession]
) -> tuple[int, int, str]:
    """A webhook trigger: its owner, its number and its address."""
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    trigger = await schedules.add_trigger(owner.id, "webhook", "Shop", "an order comes in")
    return owner.id, trigger.id, f"/hooks/{trigger.hook_token}"


async def bodies(factory: async_sessionmaker[AsyncSession]) -> list[str]:
    """The saved events."""
    async with factory() as session:
        return list((await session.scalars(select(HookEvent.body))).all())


async def test_an_event_is_saved_and_cut_to_a_safe_length(
    client: httpx.AsyncClient,
    hook: tuple[int, int, str],
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Any text will do; a very long one doesn't fill the prompt."""
    first = await client.post(hook[2], json={"order": 7})
    await client.post(hook[2], content="x" * 9000)

    assert (first.status_code, first.json()) == (202, {"status": "received"})
    saved = await bodies(database_session_factory)
    assert saved == ['{"order":7}', "x" * MAX_EVENT_LENGTH]


async def test_wrong_cancelled_and_oversized_are_refused(
    client: httpx.AsyncClient, hook: tuple[int, int, str], schedules: ScheduleService
) -> None:
    """Cancelling the trigger ends its address."""
    owner_id, trigger_id, path = hook

    assert (await client.post("/hooks/guess", content="x")).status_code == 404
    assert (await client.post(path, content="x" * (MAX_BODY_BYTES + 1))).status_code == 413
    await schedules.cancel(owner_id, trigger_id)
    assert (await client.post(path, content="x")).status_code == 404


async def test_a_flood_is_stopped_and_a_paused_trigger_stays_quiet(
    client: httpx.AsyncClient,
    hook: tuple[int, int, str],
    schedules: ScheduleService,
    database_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A program gone wild can't fill the database."""
    monkeypatch.setattr(schedules_module, "MAX_WAITING_EVENTS", 2)
    owner_id, trigger_id, path = hook

    codes = [(await client.post(path, content="x")).status_code for _ in range(3)]
    await schedules.set_paused(owner_id, trigger_id, paused=True)
    paused = await client.post(path, content="x")

    assert codes == [202, 202, 429]
    assert paused.status_code == 202
    assert len(await bodies(database_session_factory)) == 2


def test_the_address_is_kept_out_of_the_request_log() -> None:
    """Uvicorn logs every path, and this one is a secret."""
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, "%s %s", ("POST", "/hooks/s3cret"), None
    )

    assert HideHookTokens().filter(record)
    assert record.getMessage() == "POST /hooks/..."
