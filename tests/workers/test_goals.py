"""Tests for goals: work on it, remember what was found, and speak up only when there is news."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Channel, RunStatus, Schedule, ScheduleStatus
from grove.memory.conversations import ConversationStore
from grove.memory.schedules import ScheduleService
from grove.models import router as router_module
from grove.workers.worker import SERVICES_KEY, run_due_schedules
from tests.fakes import TEST_NOW, TEST_TIMEZONE, tool_call
from tests.workers.test_worker import FakeNotifier, make_services, run_statuses

GOAL = "Track my job applications and tell me when someone replies."
FRIDAY_9AM = TEST_NOW + timedelta(hours=12)
FINDINGS = AIMessage(content="Acme replied: interview on Tuesday. Globex: nothing yet.")
NEWS = "Acme replied! They want to interview you on Tuesday."


def review(**answer: object) -> AIMessage:
    """The review step's JSON answer; no news unless said otherwise."""
    defaults = {"has_news": False, "message": None, "goal_reached": False, "notes": "Acme: waiting"}
    return AIMessage(content=json.dumps({**defaults, **answer}))


class GoalSetup:
    """A daily goal set up in a web chat on Thursday evening."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        folder: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Nothing saved yet; call `add` first."""
        self.session_factory = session_factory
        self.folder = folder
        self.monkeypatch = monkeypatch
        self.store = ConversationStore(session_factory)
        self.chat_id = 0

    async def add(self, until: str | None = None, auto_approve: bool = False) -> None:
        """Save the goal, first due on Friday at 9am."""
        owner = await self.store.get_or_create_owner()
        self.chat_id = (await self.store.start_conversation(owner.id, Channel.WEB)).id
        await self.store.set_auto_approve(self.chat_id, auto_approve)
        service = ScheduleService(self.session_factory, Clock(TEST_TIMEZONE, fixed_now=TEST_NOW))
        await service.add_goal(
            owner.id, "Job hunt", GOAL, "every day at 9am", None, until, self.chat_id
        )

    async def run(self, replies: list[AIMessage], days_later: int = 0) -> FakeNotifier:
        """Fire what is due at 9am, with these model replies."""
        now = FRIDAY_9AM + timedelta(days=days_later)
        services, notifier = make_services(
            self.session_factory, self.folder, self.monkeypatch, replies, now
        )
        await run_due_schedules({SERVICES_KEY: services})
        return notifier

    async def goal(self) -> Schedule:
        """The goal as saved now."""
        async with self.session_factory() as session:
            return (await session.scalars(select(Schedule))).one()

    async def chat(self) -> list[str]:
        """Everything in the chat the goal was set up in."""
        return [message.content for message in await self.store.recent_messages(self.chat_id)]


@pytest.fixture
def setup(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> GoalSetup:
    """The goal tests' setup."""
    return GoalSetup(database_session_factory, tmp_path, monkeypatch)


async def test_a_run_without_news_is_silent_but_remembered(setup: GoalSetup) -> None:
    """Nothing is sent or added to the chat, and the next run is shown the notes."""
    await setup.add()

    first = await setup.run([AIMessage(content="No replies yet."), review()])
    model_replies = [FINDINGS, review(has_news=True, message=NEWS, notes="Acme: interview Tue")]
    second = await setup.run(model_replies, days_later=1)

    assert (first.sent, first.replies) == ([], [])
    assert [reply.text for reply in second.replies] == [NEWS]
    assert await setup.chat() == [NEWS]
    assert await run_statuses(setup.session_factory) == [RunStatus.QUIET, RunStatus.SENT]
    prompts = router_module.init_chat_model().calls
    assert GOAL in prompts[0][-1].content and "Acme: waiting" in prompts[0][-1].content
    assert (await setup.goal()).notes == "Acme: interview Tue"


async def test_a_reached_goal_says_so_and_stops(setup: GoalSetup) -> None:
    """Reached: the owner is told once, and it never runs again."""
    await setup.add()

    reached = review(has_news=True, message="You got the job!", goal_reached=True)
    first = await setup.run([FINDINGS, reached])
    second = await setup.run([], days_later=1)

    assert "You got the job!" in first.replies[0].text
    assert "stopped working on it" in first.replies[0].text
    assert second.replies == [] and second.sent == []
    assert (await setup.goal()).status == ScheduleStatus.FINISHED


async def test_the_last_run_of_a_goal_always_reports(setup: GoalSetup) -> None:
    """A goal with an end date doesn't just vanish: its last check says it ended."""
    await setup.add(until="tomorrow")

    notifier = await setup.run([AIMessage(content="Nothing."), review()])

    assert "nothing new on the last check" in notifier.replies[0].text
    assert "this goal has ended" in notifier.replies[0].text


async def test_a_goal_asks_before_changing_anything_even_in_an_auto_chat(
    setup: GoalSetup,
) -> None:
    """Nobody is watching a goal run, so the chat's Auto switch does not apply to it."""
    await setup.add(auto_approve=True)

    notifier = await setup.run([tool_call("save_note", {"text": "Acme: Tuesday"}), review()])

    [reply] = notifier.replies
    assert len(reply.approvals) == 1
    assert "I need your OK" in reply.text
    assert not list(setup.folder.glob("notes*"))
