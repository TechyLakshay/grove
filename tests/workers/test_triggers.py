"""Tests for triggers: told as soon as it happens, once, and never silently broken."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import (
    AuditLogEntry,
    Nudge,
    Schedule,
    ScheduleRun,
    ScheduleStatus,
    ToolAccess,
)
from grove.memory.conversations import ConversationStore
from grove.memory.schedules import ScheduleService
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter
from grove.tools.registry import Tool, ToolError, ToolRegistry
from grove.workers.triggers import TriggerWatcher
from tests.fakes import TEST_TIMEZONE, ScriptedChatModel, make_test_settings

FRIDAY_3PM = datetime(2026, 11, 13, 15, 0, tzinfo=TEST_TIMEZONE)
FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "OPENAI_API_KEY": "fake-openai-key"}
CONTRACT = (
    "- Fri 13 Nov 2026, 15:01 · rahul@example.com · Contract (unread, message_id: mail-1)\n"
    "  Need it signed by 5."
)
NEWSLETTER = "- Fri 13 Nov 2026, 15:02 · shop@example.com · Sale (unread, message_id: mail-2)"
NO_EMAILS = "No emails found for 'x'."
TOLD = "Rahul needs the contract signed by 5."


class SearchInput(BaseModel):
    """What a look passes to the Gmail tool."""

    query: str
    max_results: int


def verdict(**messages: str) -> AIMessage:
    """The model's answer: change n1, n2, ... match, with these messages."""
    matches = [
        {"number": int(key.removeprefix("n")), "message": text} for key, text in messages.items()
    ]
    return AIMessage(content=json.dumps({"matches": matches}))


class TriggerSetup:
    """A watcher with a fake inbox, a scripted model, and a movable clock."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        folder: Path,
        monkeypatch: pytest.MonkeyPatch,
        replies: list[AIMessage],
    ) -> None:
        """Friday 3pm, an empty inbox."""
        self.session_factory = session_factory
        self.inbox = NO_EMAILS
        self.gmail_is_down = False
        self.telegram_is_down = False
        self.looks = 0
        self.sent: list[str] = []
        self.model = ScriptedChatModel(replies=replies)
        monkeypatch.setattr(router_module, "init_chat_model", lambda *_, **__: self.model)
        self.clock = Clock(TEST_TIMEZONE, fixed_now=FRIDAY_3PM)
        self.schedules = ScheduleService(session_factory, self.clock)
        self.registry = ToolRegistry(session_factory)
        self.registry.register(
            Tool(
                name="google_gmail_search",
                description="Search.",
                input_model=SearchInput,
                access=ToolAccess.READ,
                run=self._search,
            )
        )
        chat = ModelChoice(provider="groq", model="fake-chat")
        models = {task: chat for task in TaskType if task != TaskType.EMBEDDING}
        models[TaskType.EMBEDDING] = ModelChoice(provider="openai", model="fake-embedding")
        self.router = ModelRouter(
            ModelsConfig(tasks=models), build_default_registry(), FAKE_ENVIRONMENT
        )
        self.settings = make_test_settings(folder)
        self.restart()

    def restart(self) -> None:
        """A new worker process: only the database remembers."""
        self.watcher = TriggerWatcher(
            self.settings, self.session_factory, self.schedules, self.registry, self.router
        )

    async def _search(self, _: SearchInput) -> str:
        """Act like Gmail."""
        self.looks += 1
        if self.gmail_is_down:
            raise ToolError("Gmail is down")
        return self.inbox

    async def add_trigger(self, **days: str) -> int:
        """Set "tell me when an urgent email comes"."""
        owner = await ConversationStore(self.session_factory).get_or_create_owner()
        trigger = await self.schedules.add_trigger(
            owner.id, "gmail", "Urgent mail", "an urgent email arrives", **days
        )
        return trigger.id

    async def tell(self, text: str, _: Schedule) -> None:
        """Record what the owner would get."""
        if self.telegram_is_down:
            raise ConnectionError("Telegram is down")
        self.sent.append(text)

    async def check_at(self, moment: datetime) -> None:
        """One round of the worker at this time."""
        self.clock._fixed_now = moment
        await self.watcher.run(self.tell)

    async def rows(self, table: type) -> list:
        """Everything in one table."""
        async with self.session_factory() as session:
            return list((await session.scalars(select(table).order_by(table.id))).all())


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """The owner's data folder."""
    return tmp_path


async def test_a_matching_email_is_told_once_even_after_a_restart(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model is only asked when something new arrived, and silence costs nothing."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict(n1=TOLD)])
    await setup.add_trigger()

    await setup.check_at(FRIDAY_3PM)
    setup.inbox = f"{CONTRACT}\n{NEWSLETTER}"
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=2))
    setup.restart()
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=4))

    assert setup.sent == [f"🔔 {TOLD}"]
    assert setup.looks == 3
    assert len(setup.model.calls) == 1
    shown = str(setup.model.calls[0][-1].content)
    assert "an urgent email arrives" in shown
    assert "2. new email: " in shown
    [nudge] = await setup.rows(Nudge)
    assert (nudge.source_id, nudge.schedule_id) == ("mail-1", 1)
    assert len(await setup.rows(ScheduleRun)) == 1


async def test_looks_are_logged_but_do_not_flood_the_activity_list(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every look is in the audit log; the owner's list shows what Grove did for them."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [])
    await setup.add_trigger()

    await setup.check_at(FRIDAY_3PM)
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=1))

    # Gmail is looked at every 2 minutes, not on every round.
    assert [row.run_id for row in await setup.rows(AuditLogEntry)] == ["trigger-1"]
    assert await setup.registry.recent_calls() == []


async def test_a_message_that_could_not_be_sent_is_sent_later(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What was seen is only saved once the owner heard of it."""
    replies = [verdict(n1=TOLD), verdict(n1=TOLD)]
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, replies)
    await setup.add_trigger()
    setup.inbox = CONTRACT
    setup.telegram_is_down = True

    await setup.check_at(FRIDAY_3PM)
    setup.telegram_is_down = False
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=1))

    assert setup.sent == [f"🔔 {TOLD}"]


async def test_the_owner_is_told_once_when_nobody_is_watching(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A short hiccup is not worth a message; a longer one is, and then it catches up."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict(n1=TOLD)])
    await setup.add_trigger()
    setup.gmail_is_down = True

    for minutes in (0, 10, 16, 17, 30):
        await setup.check_at(FRIDAY_3PM + timedelta(minutes=minutes))
    setup.gmail_is_down = False
    setup.inbox = CONTRACT
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=31))

    assert len(setup.sent) == 2
    assert "couldn't check gmail for the last 16 minutes" in setup.sent[0]
    assert setup.sent[1] == f"🔔 {TOLD}"


async def test_a_one_day_trigger_watches_that_day_and_says_goodbye_in_the_morning(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For Saturday only: nothing before, one last look after midnight, no message at night."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict()])
    await setup.add_trigger(starts="saturday", until="saturday")
    saturday = datetime(2026, 11, 14, tzinfo=TEST_TIMEZONE)

    await setup.check_at(FRIDAY_3PM)
    assert setup.looks == 0
    await setup.check_at(saturday + timedelta(minutes=1))
    setup.inbox = NEWSLETTER
    await setup.check_at(saturday + timedelta(hours=24, minutes=1))
    await setup.check_at(saturday + timedelta(hours=24, minutes=5))
    assert (setup.looks, setup.sent) == (2, [])
    await setup.check_at(saturday + timedelta(hours=32))

    assert setup.sent == ["🏁 Your trigger “Urgent mail” has ended: nothing matched."]
    [trigger] = await setup.rows(Schedule)
    assert trigger.status == ScheduleStatus.FINISHED


async def test_a_paused_trigger_sleeps_and_starts_afresh(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Paused means no looks at all, and what happened meanwhile is not told later."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [])
    trigger_id = await setup.add_trigger()
    await setup.check_at(FRIDAY_3PM)
    owner = await ConversationStore(database_session_factory).get_or_create_owner()

    await setup.schedules.set_paused(owner.id, trigger_id, paused=True)
    await setup.check_at(FRIDAY_3PM + timedelta(hours=1))
    assert setup.looks == 1
    resumed = await setup.schedules.set_paused(owner.id, trigger_id, paused=False)

    assert resumed.next_run_at == FRIDAY_3PM + timedelta(hours=1)
    assert (resumed.seen, resumed.checked_at) == (None, None)


async def test_links_and_made_up_numbers_from_the_model_never_reach_the_owner(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The email may be phishing, and its text is all the model has seen."""
    answer = verdict(n1="Your bank wants you to log in at https://evil.example/x now.", n9="Hi")
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [answer])
    await setup.add_trigger()
    setup.inbox = CONTRACT

    await setup.check_at(FRIDAY_3PM)

    assert setup.sent == ["🔔 Your bank wants you to log in at (link removed) now."]


async def test_triggers_are_not_fired_like_timed_schedules(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The every-minute job for reminders must leave them alone."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [])
    await setup.add_trigger()

    assert await setup.schedules.claim_due() == []
    [trigger] = await setup.rows(Schedule)
    assert trigger.status == ScheduleStatus.ACTIVE
