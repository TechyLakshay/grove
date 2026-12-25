"""Tests for the planner tools: to-dos and schedules change only through these, visibly."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import Channel, Schedule, ToolAccess, ToolCallStatus
from grove.memory.conversations import ConversationStore
from grove.memory.schedules import ScheduleService
from grove.memory.todos import TodoService
from grove.tools.builtin.planner import build_schedule_tools, build_todo_tools
from grove.tools.registry import ToolRegistry, always_asks
from grove.tools.watching import AppReadError, Look
from tests.fakes import TEST_CLOCK

PLANNER_TOOLS = [
    "add_todo",
    "move_todo",
    "complete_todo",
    "drop_todo",
    "set_reminder",
    "schedule_action",
    "add_goal",
    "add_trigger",
    "pause_schedule",
    "move_schedule",
    "cancel_schedule",
]


@pytest.fixture
def registry(database_session_factory: async_sessionmaker[AsyncSession]) -> ToolRegistry:
    """A registry with the planner tools, saving for the test owner."""
    store = ConversationStore(database_session_factory)

    async def owner_id() -> int:
        """The test owner's ID."""
        return (await store.get_or_create_owner()).id

    registry = ToolRegistry(database_session_factory)
    todo_service = TodoService(database_session_factory, TEST_CLOCK)
    schedule_service = ScheduleService(database_session_factory, TEST_CLOCK)
    for tool in [
        *build_todo_tools(todo_service, owner_id),
        *build_schedule_tools(schedule_service, owner_id, {"gmail", "github"}),
    ]:
        registry.register(tool)
    return registry


async def test_add_and_finish_a_to_do(registry: ToolRegistry) -> None:
    """The model is told the number and worked-out date, and finishing it says so."""
    added = await registry.call("chat-1", "add_todo", {"title": "Buy mirrors", "due": "Saturday"})
    finished = await registry.call("chat-1", "complete_todo", {"todo_ids": [1]})

    assert added.output == "Added to-do #1 Buy mirrors (due: Saturday = Sat 14 Nov)."
    assert finished.output.startswith("Marked done: #1 Buy mirrors.")


async def test_an_unknown_to_do_number_is_an_error(registry: ToolRegistry) -> None:
    """A made-up number changes nothing, and the model is told."""
    result = await registry.call("chat-1", "drop_todo", {"todo_ids": [99]})

    assert result.status == ToolCallStatus.ERROR
    assert "no open to-do #99" in result.output


async def test_reminder_is_set_with_the_exact_time(registry: ToolRegistry) -> None:
    """Said at 9 pm on Thursday: "kal subah 7 baje" is Friday 7 am."""
    arguments = {"what": "Gym", "when": "kal subah 7 baje"}

    result = await registry.call("chat-1", "set_reminder", arguments)

    assert result.output == (
        "Reminder set: #s1 Fri 13 Nov, 07:00 AM: Gym. Tell the owner this exact time."
    )


async def test_repeating_job_from_the_13_nov_chat(registry: ToolRegistry) -> None:
    """The request that failed before: greet every day at 8 AM with pending tasks."""
    arguments = {
        "instruction": "Greet the owner and list today's pending to-dos.",
        "when": "every day at 8:00 AM",
    }

    result = await registry.call("chat-1", "schedule_action", arguments)

    assert result.status == ToolCallStatus.OK
    assert "Fri 13 Nov, 08:00 AM 🔁 every day: Greet the owner" in result.output


@pytest.mark.parametrize("when", ["someday", "today 6 pm", "every day"])
async def test_unclear_times_ask_for_a_clear_time(registry: ToolRegistry, when: str) -> None:
    """A vague, past, or time-less repeating time saves nothing and asks for a clear time."""
    result = await registry.call("chat-1", "set_reminder", {"what": "Gym", "when": when})

    assert result.status == ToolCallStatus.ERROR
    assert "Ask the owner for a clear time" in result.output


async def test_move_and_cancel_a_schedule(registry: ToolRegistry) -> None:
    """A schedule can be moved (keeping its repeat) and stopped by its number."""
    arguments = {"what": "Read", "when": "9pm", "repeat": "daily"}
    await registry.call("chat-1", "set_reminder", arguments)

    moved = await registry.call("chat-1", "move_schedule", {"schedule_ids": [1], "when": "10pm"})
    cancelled = await registry.call("chat-1", "cancel_schedule", {"schedule_ids": [1]})

    assert "10:00 PM 🔁 every day: Read" in moved.output
    assert cancelled.output == "Cancelled #s1: Read. It will not fire again."


def test_planner_tools_change_only_groves_own_lists(registry: ToolRegistry) -> None:
    """No approval prompt: they change Grove's lists, never the outside world."""
    assert all(registry.find(name).access == ToolAccess.INTERNAL for name in PLANNER_TOOLS)


async def test_several_to_dos_move_in_one_call(registry: ToolRegistry) -> None:
    """Moving several to-dos is one tool call, and a wrong number is reported."""
    for title in ("Work on Grove", "Update resume"):
        await registry.call("chat-1", "add_todo", {"title": title, "due": "tomorrow"})

    result = await registry.call("chat-1", "move_todo", {"todo_ids": [1, 2, 99], "due": "today"})

    assert result.status == ToolCallStatus.OK
    assert result.output.splitlines() == [
        "Moved: #1 Work on Grove (due: today = Thu 12 Nov)",
        "Moved: #2 Update resume (due: today = Thu 12 Nov)",
        "Not found (nothing changed): #99.",
    ]


async def test_a_schedule_remembers_the_chat_it_was_set_up_in(
    registry: ToolRegistry, database_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Asked in chat 12, the job is saved with chat 12, so its result is delivered there."""
    store = ConversationStore(database_session_factory)
    owner = await store.get_or_create_owner()
    chat = await store.start_conversation(owner.id, Channel.WEB)

    await registry.call(
        "chat-9",
        "schedule_action",
        {"instruction": "Send the best thought of the day.", "when": "in 1 minute"},
        f"conversation-{chat.id}",
    )

    async with database_session_factory() as session:
        saved = (await session.scalars(select(Schedule))).one()
    assert saved.conversation_id == chat.id


async def test_a_goal_can_be_set_paused_and_resumed(registry: ToolRegistry) -> None:
    """The model is told the worked-out time, and pausing twice says there is nothing to do."""
    goal = {"goal": "Tell me when the phone is under 60k", "title": "Phone price"}

    added = await registry.call("chat-1", "add_goal", {**goal, "when": "every day at 9am"})
    paused = await registry.call("chat-1", "pause_schedule", {"schedule_ids": [1]})
    again = await registry.call("chat-1", "pause_schedule", {"schedule_ids": [1]})
    resume = {"schedule_ids": [1], "paused": False}
    resumed = await registry.call("chat-1", "pause_schedule", resume)

    assert added.output.startswith("Goal set: #s1 Fri 13 Nov, 09:00 AM 🔁 every day: Tell me when")
    assert paused.output.startswith("Paused: #s1 ⏸ paused")
    assert again.status == ToolCallStatus.ERROR
    assert resumed.output.startswith("Resumed: #s1 Fri 13 Nov, 09:00 AM")


@pytest.mark.parametrize(
    ("when", "until", "problem"),
    [
        ("tomorrow 9am", None, "needs a repeat"),
        ("every 15 minutes", None, "at most once an hour"),
        ("every monday at 9am", "tomorrow", "end date is before the first run"),
    ],
)
async def test_goals_that_make_no_sense_are_refused(
    registry: ToolRegistry, when: str, until: str | None, problem: str
) -> None:
    """A goal needs a sensible repeat, and an end after its first run."""
    arguments = {"goal": "Watch it", "title": "Watch", "when": when, "until": until}

    result = await registry.call("chat-1", "add_goal", arguments)

    assert result.status == ToolCallStatus.ERROR
    assert problem in result.output


URGENT = {"app": "gmail", "title": "Urgent mail", "what": "an urgent email arrives"}


@pytest.mark.parametrize(
    ("days", "window"),
    [
        # TEST_NOW is Thursday 12 Nov 2026, 9pm.
        ({}, "from now on"),
        ({"until": "sunday"}, "until Sun 15 Nov"),
        ({"starts": "tomorrow", "until": "tomorrow"}, "on Fri 13 Nov"),
        ({"starts": "saturday"}, "from Sat 14 Nov"),
        ({"starts": "today", "until": "today"}, "until Thu 12 Nov"),
    ],
)
async def test_a_trigger_needs_no_time_only_optional_days(
    registry: ToolRegistry, days: dict[str, str], window: str
) -> None:
    """Just "tomorrow" is that one day; nothing said means from now on."""
    result = await registry.call("chat-1", "add_trigger", {**URGENT, **days})

    assert result.output.startswith(f"Trigger set: #s1 🔔 gmail, {window}: an urgent email arrives")


async def test_a_trigger_can_be_paused_but_not_moved_to_a_time(registry: ToolRegistry) -> None:
    """It has no clock time, and the model is told what to do instead."""
    await registry.call("chat-1", "add_trigger", URGENT)

    moved = await registry.call(
        "chat-1", "move_schedule", {"schedule_ids": [1], "when": "tomorrow 5pm"}
    )
    paused = await registry.call("chat-1", "pause_schedule", {"schedule_ids": [1]})

    assert moved.status == ToolCallStatus.ERROR
    assert "cancel it and add a new one" in moved.output
    assert paused.output.startswith("Paused: #s1 ⏸ paused")


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"app": "calendar"}, "calendar is not connected"),
        ({"until": "yesterday"}, "already over"),
        ({"starts": "whenever"}, "could not work out a first day"),
    ],
)
async def test_a_trigger_that_cannot_work_is_refused(
    registry: ToolRegistry, change: dict[str, str], problem: str
) -> None:
    """Better an error now than a trigger that never fires."""
    result = await registry.call("chat-1", "add_trigger", {**URGENT, **change})

    assert result.status == ToolCallStatus.ERROR
    assert problem in result.output


async def test_a_github_trigger_without_a_repo_says_ci_is_not_watched(
    registry: ToolRegistry,
) -> None:
    """So Grove doesn't promise to report failed CI runs it will never see."""
    trigger = {"app": "github", "title": "Reviews", "what": "someone asks for my review"}

    everywhere = await registry.call("chat-1", "add_trigger", trigger)
    one_repo = await registry.call("chat-1", "add_trigger", {**trigger, "target": "acme/shop"})

    assert "no CI runs" in everywhere.output
    assert "github acme/shop, from now on" in one_repo.output
    assert "no CI runs" not in one_repo.output


async def test_a_trigger_that_cannot_work_is_refused_at_once(
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The owner hears now that a page can't be read, not after days of silence."""
    store = ConversationStore(database_session_factory)

    async def owner_id() -> int:
        """The test owner's ID."""
        return (await store.get_or_create_owner()).id

    async def blocked(app: str, target: str | None, _: object) -> Look:
        """Act like a site that refuses bots."""
        raise AppReadError(f"{target} blocked Grove")

    registry = ToolRegistry(database_session_factory)
    schedules = ScheduleService(database_session_factory, TEST_CLOCK)
    for tool in build_schedule_tools(schedules, owner_id, {"web_page", "webhook"}, blocked):
        registry.register(tool)
    page = {"app": "web_page", "what": "tickets open", "title": "Tickets"}

    no_link = await registry.call("chat-1", "add_trigger", page)
    refused = await registry.call("chat-1", "add_trigger", {**page, "target": "tickets.example"})
    private = {**page, "target": "https://app.notion.com/p/440f"}
    login_page = await registry.call("chat-1", "add_trigger", private)
    hook = await registry.call("chat-1", "add_trigger", {**page, "app": "webhook"})

    assert "target must be the page's link" in no_link.output
    assert "https://tickets.example blocked Grove" in refused.output
    assert "app.notion.com needs the owner's login" in login_page.output
    [saved] = await schedules.active(await owner_id())
    assert saved.app == "webhook"
    # The secret address is for the owner's eyes; the model's answers end up in logs.
    assert saved.hook_token not in hook.output
    assert "Copy address" in hook.output


@pytest.mark.parametrize(
    ("run_id", "tool", "asks"),
    [
        ("chat-1", "google_gmail_send", False),
        ("on-trigger-5-20261225", "google_gmail_send", True),
        # Otherwise a chat on Auto could hand out lasting permission without the owner's tap.
        ("chat-1", "let_trigger_act_alone", True),
    ],
)
def test_some_actions_ask_even_on_auto(run_id: str, tool: str, asks: bool) -> None:
    """Auto and "Always allow" never cover these."""
    assert always_asks(run_id, tool) is asks
