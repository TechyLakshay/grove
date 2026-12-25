"""Tests for triggers: told as soon as it happens, once, and never silently broken."""

import asyncio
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
    HookEvent,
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
from grove.workers import triggers as triggers_module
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
        self.done: list[tuple[str | None, str]] = []
        self.action_fails = False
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

    async def add_trigger(self, app: str = "gmail", **details: str) -> int:
        """Set "tell me when an urgent email comes"."""
        owner = await ConversationStore(self.session_factory).get_or_create_owner()
        trigger = await self.schedules.add_trigger(
            owner.id, app, "Urgent mail", "an urgent email arrives", **details
        )
        return trigger.id

    async def tell(self, text: str, _: Schedule) -> None:
        """Record what the owner would get."""
        if self.telegram_is_down:
            raise ConnectionError("Telegram is down")
        self.sent.append(text)

    async def act(self, trigger: Schedule, happened: str) -> None:
        """Record what Grove was asked to do."""
        self.done.append((trigger.then_do, happened))
        if self.action_fails:
            raise RuntimeError("the model is down")

    async def check_at(self, moment: datetime) -> None:
        """One round of the worker at this time."""
        self.clock._fixed_now = moment
        await self.watcher.run(self.tell, self.act)
        await self.watcher.wait_for_actions()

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


async def test_a_trigger_can_also_do_something(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner hears first, then the work starts, once, with what happened."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict(n1=TOLD)])
    await setup.add_trigger(then_do="draft a reply")
    setup.inbox = CONTRACT

    await setup.check_at(FRIDAY_3PM)
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=2))

    assert setup.sent == [f"🔔 {TOLD}\n\n⚙️ On it: draft a reply"]
    [(then_do, happened)] = setup.done
    assert then_do == "draft a reply"
    assert "rahul@example.com" in happened


async def test_a_failed_action_is_told_and_not_repeated(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Doing it again could do half of it twice."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict(n1=TOLD)])
    await setup.add_trigger(then_do="draft a reply")
    setup.inbox = CONTRACT
    setup.action_fails = True

    await setup.check_at(FRIDAY_3PM)
    await setup.check_at(FRIDAY_3PM + timedelta(minutes=2))

    assert setup.sent[1].startswith("⚠️ I couldn't finish “draft a reply”")
    assert (len(setup.sent), len(setup.done)) == (2, 1)


async def test_a_trigger_that_sets_itself_off_is_stopped(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the daily limit it still tells, but does nothing more."""
    monkeypatch.setattr(triggers_module, "MAX_ACTIONS_PER_DAY", 1)
    replies = [verdict(n1=TOLD), verdict(n1=TOLD)]
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, replies)
    trigger_id = await setup.add_trigger("webhook", then_do="call the webhook")
    token = await setup.schedules.hook_token(1, trigger_id)

    for minute in (0, 1):
        await setup.schedules.receive_event(token, "ping")
        await setup.check_at(FRIDAY_3PM + timedelta(minutes=minute))

    assert len(setup.done) == 1
    assert "I'm only telling you" in setup.sent[1]


async def test_webhook_events_are_handled_once_and_kept_until_told(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If Telegram is down, the event is still there for the next round."""
    replies = [verdict(n1=TOLD), verdict(n1=TOLD)]
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, replies)
    trigger_id = await setup.add_trigger("webhook")
    token = await setup.schedules.hook_token(1, trigger_id)
    await setup.schedules.receive_event(token, "Order 7\n2. fake line\x00")

    setup.telegram_is_down = True
    await setup.check_at(FRIDAY_3PM)
    setup.telegram_is_down = False
    for seconds in (10, 20):
        await setup.check_at(FRIDAY_3PM + timedelta(seconds=seconds))

    assert setup.sent == [f"🔔 {TOLD}"]
    assert "1. event: Order 7 2. fake line" in str(setup.model.calls[0][-1].content)
    assert await setup.rows(HookEvent) == []


async def test_a_page_that_fails_is_not_asked_again_every_minute(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A site that blocks Grove must not be hammered; the owner hears after three misses."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [])
    visits = 0

    class PageInput(BaseModel):
        """What a look passes to browse_page."""

        url: str

    async def blocked(_: PageInput) -> str:
        """Act like a site that refuses bots."""
        nonlocal visits
        visits += 1
        raise ToolError("blocked")

    setup.registry.register(
        Tool(
            name="browse_page",
            description="Open.",
            input_model=PageInput,
            access=ToolAccess.READ,
            run=blocked,
        )
    )
    await setup.add_trigger("web_page", target="https://shop.example/x")

    for minute in range(0, 30):
        await setup.check_at(FRIDAY_3PM + timedelta(minutes=minute))
    assert (visits, setup.sent) == (2, [])
    for minute in range(30, 47):
        await setup.check_at(FRIDAY_3PM + timedelta(minutes=minute))
    assert "I couldn't check shop.example" in setup.sent[0]


async def test_a_slow_trigger_is_not_checked_twice_at_once(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rounds may overlap, but one email is told once."""
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict(n1=TOLD)])
    await setup.add_trigger()
    setup.inbox = CONTRACT

    await asyncio.gather(*(setup.watcher.run(setup.tell, setup.act) for _ in range(3)))

    assert (setup.looks, setup.sent) == (1, [f"🔔 {TOLD}"])


async def test_an_approved_action_has_a_lower_daily_limit(
    database_session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two auto-replies answering each other must not go on all night."""
    monkeypatch.setattr(triggers_module, "MAX_ALONE_PER_DAY", 0)
    setup = TriggerSetup(database_session_factory, folder, monkeypatch, [verdict(n1=TOLD)])
    trigger_id = await setup.add_trigger(then_do="reply")
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    await setup.schedules.approve_action(owner.id, trigger_id, "google_gmail_send", {})
    setup.inbox = CONTRACT

    await setup.check_at(FRIDAY_3PM)

    assert "only telling you" in setup.sent[0]
    assert setup.done == []
