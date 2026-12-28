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
from grove.memory.schedules import ScheduleService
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
        self.schedules = ScheduleService(session_factory, self.clock)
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
            self.schedules,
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

    async def send(self, text: str) -> int:
        """Record what the owner would get, and save it to a chat like the worker does."""
        self.sent.append(text)
        owner = await self.store.get_or_create_owner()
        chat = await self.store.start_conversation(owner.id, Channel.TELEGRAM)
        return (await self.store.add_message(chat.id, MessageRole.ASSISTANT, text)).id

    async def run(self) -> None:
        """Check once."""
        await self.check_in.run(self.send)

    async def owner_wrote(self, text: str, at: datetime) -> int:
        """Add a chat message from the owner at a given time, and return its number."""
        owner = await self.store.get_or_create_owner()
        chat = await self.store.start_conversation(owner.id, Channel.WEB)
        message = await self.store.add_message(chat.id, MessageRole.USER, text)
        async with self.session_factory() as session:
            await session.execute(
                update(Message).where(Message.id == message.id).values(created_at=at)
            )
            await session.commit()
        return message.id

    async def asked_for_weather_on(self, days_ago: list[int]) -> list[int]:
        """The owner asked for the weather on these mornings; returns the message numbers."""
        return [
            await self.owner_wrote("weather today?", FRIDAY_3PM - timedelta(days=days, hours=7))
            for days in days_ago
        ]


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


WEATHER_REMARK = "You've asked for the weather three mornings now. Want me to send it at 8?"


def habit(evidence: list[int], message: str = WEATHER_REMARK) -> AIMessage:
    """The model's answer: this habit, shown by these messages."""
    answer = {"tell_owner": True, "evidence": evidence, "message": message}
    return AIMessage(content=json.dumps(answer))


async def test_a_habit_is_asked_about_once_and_not_again_from_the_same_messages(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only from 5 PM, once a day; the next day the same three messages prove nothing new."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [])
    setup.emails = "No emails."
    evidence = await setup.asked_for_weather_on([3, 2, 1])
    setup.model.replies = [habit(evidence), habit(evidence)]

    await setup.run()
    assert setup.model.calls == []
    for later in (timedelta(hours=2), timedelta(hours=3), timedelta(days=1, hours=2)):
        setup.move_clock(FRIDAY_3PM + later)
        await setup.run()

    assert setup.sent == [WEATHER_REMARK]
    assert len(setup.model.calls) == 2
    next_day_prompt = setup.model.calls[1][-1].content
    assert f"<already_told>\n- {WEATHER_REMARK}" in next_day_prompt
    assert f"{evidence[0]} | Tue 10 Nov 08:00 | weather today?" in next_day_prompt


@pytest.mark.parametrize(
    ("days_ago", "made_up", "message"),
    [
        ([3, 2, 1], [9991, 9992, 9993], WEATHER_REMARK),
        ([2, 1, 1, 1, 0], [], WEATHER_REMARK),
        ([3, 2, 1], [], "See https://example.com"),
    ],
)
async def test_a_habit_the_messages_do_not_show_is_never_mentioned(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    days_ago: list[int],
    made_up: list[int],
    message: str,
) -> None:
    """Made-up messages, too few different days, or a link: Grove stays silent."""
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, [])
    setup.emails = "No emails."
    evidence = await setup.asked_for_weather_on(days_ago)
    # The last case above leaves out today's message, so only two days are shown.
    shown = made_up or evidence[: 3 if len(days_ago) == 3 else 4]
    setup.model.replies = [habit(shown, message)]
    setup.move_clock(FRIDAY_3PM + timedelta(hours=2))

    await setup.run()

    assert setup.sent == []
    assert len(setup.model.calls) == 1


async def test_a_check_in_says_why_and_its_topic_can_be_silenced(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reason is under the message; a quiet topic is in later prompts until it is undone."""
    answer = {"tell_owner": True, "source_id": "mail-1", "message": NUDGE_TEXT}
    answer |= {"why": "Rahul wrote 10 minutes ago.", "topic": "contract emails"}
    stay_silent = decision(message=None)
    replies = [AIMessage(content=json.dumps(answer)), stay_silent, stay_silent]
    setup = CheckInSetup(database_session_factory, tmp_path, monkeypatch, replies)
    await setup.run()
    owner = await setup.store.get_or_create_owner()
    chat = await setup.store.latest_conversation(owner.id, Channel.TELEGRAM)
    [message] = await setup.store.recent_messages(chat.id)

    assert await setup.store.quiet_choices(chat.id) == {message.id: False}
    for quiet, minutes in ((True, 30), (False, 60)):
        assert await setup.store.set_quiet(owner.id, message.id, quiet)
        setup.emails = EMAIL.replace("mail-1", f"mail-{minutes}")
        setup.move_clock(FRIDAY_3PM + timedelta(minutes=minutes))
        await setup.run()

    assert setup.sent == [f"{NUDGE_TEXT}\n\nWhy now: Rahul wrote 10 minutes ago."]
    prompts = [call[-1].content for call in setup.model.calls]
    silenced = ["<quiet_topics>\n- contract emails" in prompt for prompt in prompts]
    assert silenced == [False, True, False]
    assert not await setup.store.set_quiet(owner.id, message.id + 100, True)
