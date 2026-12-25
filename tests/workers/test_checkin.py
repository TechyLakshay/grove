"""Tests for the check-in: when Grove speaks up unasked, and above all when it doesn't."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Channel, Message, MessageRole, Nudge, ToolAccess
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import UserFile
from grove.memory.todos import TodoService
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter
from grove.tools.registry import Tool, ToolError, ToolRegistry
from grove.workers.checkin import CheckIn, is_quiet_hour
from tests.fakes import TEST_TIMEZONE, ScriptedChatModel, make_test_settings

FRIDAY_3PM = datetime(2026, 11, 13, 15, 0, tzinfo=TEST_TIMEZONE)
FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "OPENAI_API_KEY": "fake-openai-key"}
EMAIL = "- Fri 14:50 · rahul@example.com · Contract today? (unread, message_id: mail-1)"
NUDGE_TEXT = "Rahul is waiting for the contract today. Want me to draft a reply?"


class AnyInput(BaseModel):
    """Accepts what the check-in passes to either Google tool."""

    query: str = ""
    max_results: int = 0
    start_date: str = ""
    days: int = 0


def decision(source_id: str | None = "mail-1", message: str | None = NUDGE_TEXT) -> AIMessage:
    """The model's answer: tell the owner this (or stay silent, without a message)."""
    answer = {"tell_owner": message is not None, "source_id": source_id, "message": message}
    return AIMessage(content=json.dumps(answer))


class CheckInSetup:
    """A check-in with fake email and calendar, a scripted model, and a movable clock."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        folder: Path,
        monkeypatch: pytest.MonkeyPatch,
        replies: list[AIMessage],
    ) -> None:
        """Friday 3pm, one unread email, an empty calendar."""
        self.session_factory = session_factory
        self.emails = EMAIL
        self.email_queries: list[str] = []
        self.email_is_down = False
        self.sent: list[str] = []
        self.model = ScriptedChatModel(replies=replies)
        monkeypatch.setattr(router_module, "init_chat_model", lambda *_, **__: self.model)
        self.clock = Clock(TEST_TIMEZONE, fixed_now=FRIDAY_3PM)
        self.store = ConversationStore(session_factory)
        self.todos = TodoService(session_factory, self.clock)
        chat = ModelChoice(provider="groq", model="fake-chat")
        models = {task: chat for task in TaskType if task != TaskType.EMBEDDING}
        models[TaskType.EMBEDDING] = ModelChoice(provider="openai", model="fake-embedding")
        self.check_in = CheckIn(
            make_test_settings(folder),
            session_factory,
            self.clock,
            self._registry(),
            self.todos,
            self.store,
            ModelRouter(ModelsConfig(tasks=models), build_default_registry(), FAKE_ENVIRONMENT),
            UserFile(folder),
        )

    def _registry(self) -> ToolRegistry:
        """The two Google tools the check-in reads."""
        registry = ToolRegistry(self.session_factory)
        for name, run in {
            "google_gmail_search": self._search_email,
            "google_calendar_events": self._read_calendar,
        }.items():
            registry.register(
                Tool(
                    name=name,
                    description="Read.",
                    input_model=AnyInput,
                    access=ToolAccess.READ,
                    run=run,
                )
            )
        return registry

    async def _search_email(self, tool_input: AnyInput) -> str:
        """Act like Gmail, remembering what was asked."""
        if self.email_is_down:
            raise ToolError("Gmail is down")
        self.email_queries.append(tool_input.query)
        return self.emails

    async def _read_calendar(self, _tool_input: AnyInput) -> str:
        """An empty day."""
        return "Nothing on the calendar."

    def move_clock(self, now: datetime) -> None:
        """Continue at another time."""
        self.clock._fixed_now = now

    async def send(self, text: str) -> None:
        """Record what the owner would get."""
        self.sent.append(text)

    async def run(self) -> None:
        """Check once."""
        await self.check_in.run(self.send)

    async def owner_wrote(self, text: str, at: datetime) -> None:
        """Add a chat message from the owner at a given time."""
        owner = await self.store.get_or_create_owner()
        chat = await self.store.start_conversation(owner.id, Channel.WEB)
        message = await self.store.add_message(chat.id, MessageRole.USER, text)
        async with self.session_factory() as session:
            await session.execute(
                update(Message).where(Message.id == message.id).values(created_at=at)
            )
            await session.commit()


async def test_something_that_matters_is_told_once_a_day(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The email is told once; seen again half an hour later, the model isn't even asked."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [decision()])

    await setup.run()
    setup.move_clock(FRIDAY_3PM + timedelta(minutes=30))
    await setup.run()

    assert setup.sent == [NUDGE_TEXT]
    assert len(setup.model.calls) == 1
    async with database_session_factory() as session:
        nudges = (await session.scalars(select(Nudge))).all()
    assert [(nudge.source_id, nudge.message) for nudge in nudges] == [("mail-1", NUDGE_TEXT)]


async def test_the_next_check_only_asks_for_newer_email(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first check looks back a day; the next one starts where the first ended."""
    silent = decision(None, None)
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [silent, silent])

    await setup.run()
    setup.move_clock(FRIDAY_3PM + timedelta(minutes=30))
    await setup.run()

    day_before = int((FRIDAY_3PM - timedelta(hours=24)).timestamp())
    assert [query.split("after:")[1] for query in setup.email_queries] == [
        str(day_before),
        str(int(FRIDAY_3PM.timestamp())),
    ]
    assert setup.sent == []


async def test_a_failed_read_is_looked_at_again_next_time(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gmail was down for one check: the next one still covers that time, so nothing is lost."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [decision()])
    setup.email_is_down = True
    await setup.run()
    setup.email_is_down = False
    half_past_three = FRIDAY_3PM + timedelta(minutes=30)
    setup.move_clock(half_past_three)

    await setup.run()

    day_before = int((half_past_three - timedelta(hours=24)).timestamp())
    assert setup.email_queries[0].endswith(f"after:{day_before}")
    assert setup.sent == [NUDGE_TEXT]


@pytest.mark.parametrize(
    "answer",
    [
        decision(source_id="made-up"),
        decision(message="Your account is locked, open https://example.com/login now."),
    ],
)
async def test_made_up_sources_and_links_are_never_sent(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: AIMessage,
) -> None:
    """A phishing link or an invented email must not reach the owner as Grove's own words."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [answer])

    await setup.run()

    assert setup.sent == []


async def test_grove_stays_silent_at_night_and_during_a_chat(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 11pm, or minutes after the owner wrote, nothing is read and no model is asked."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [])

    setup.move_clock(FRIDAY_3PM.replace(hour=23))
    await setup.run()
    setup.move_clock(FRIDAY_3PM)
    await setup.owner_wrote("hey grove", at=FRIDAY_3PM - timedelta(minutes=3))
    await setup.run()

    assert setup.email_queries == []
    assert setup.model.calls == []


async def test_the_daily_limit_is_kept(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five things matter, but after four messages Grove stops for the day."""
    replies = [decision(f"mail-{number}") for number in range(5)]
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, replies)
    setup.emails = "\n".join(f"- (message_id: mail-{number})" for number in range(5))

    for half_hours in range(5):
        setup.move_clock(FRIDAY_3PM + timedelta(minutes=30 * half_hours))
        await setup.run()

    assert len(setup.sent) == 4


async def test_the_model_sees_due_to_dos_and_the_mood_of_the_chat(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only to-dos that are due are shown, next to what the owner said earlier today."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [decision("todo-1")])
    owner = await setup.store.get_or_create_owner()
    await setup.todos.add(owner.id, "Send the invoice", "today")
    await setup.todos.add(owner.id, "Plan the trip", "next friday")
    await setup.owner_wrote("i am tired today", at=FRIDAY_3PM - timedelta(hours=2))

    await setup.run()

    data = setup.model.calls[0][-1].content
    assert "Send the invoice" in data and "Plan the trip" not in data
    assert "Owner: i am tired today" in data
    assert setup.sent == [NUDGE_TEXT]


@pytest.mark.parametrize(
    ("hour", "start", "end", "quiet"),
    [(23, 22, 8, True), (7, 22, 8, True), (8, 22, 8, False), (14, 13, 15, True), (9, 0, 0, False)],
)
def test_quiet_hours_may_run_past_midnight(hour: int, start: int, end: int, quiet: bool) -> None:
    """22 to 8 covers the night; the same start and end means no quiet hours."""
    assert is_quiet_hour(hour, start, end) == quiet
