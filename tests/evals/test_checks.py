"""Tests for the eval checks and harness, with no real model: part of the normal test run."""

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.models.tracing import Tracer
from tests.agent.test_runner import make_router
from tests.evals.checks import (
    EvalTask,
    Expectations,
    ExpectedCall,
    Outcome,
    ToolCallRecord,
    check_calls,
    check_reply,
    load_tasks,
    text_matches,
)
from tests.evals.harness import open_eval_grove
from tests.fakes import ScriptedChatModel, tool_call

WRITE_TOOLS = {"google_calendar_add_event", "add_todo"}
ADD_GYM = ToolCallRecord(
    tool="google_calendar_add_event",
    arguments={"title": "Gym with Rahul", "day": "2026-12-15", "start_time": "07:00"},
)


def outcome(
    ran: list[ToolCallRecord] | None = None, waiting: list[ToolCallRecord] | None = None
) -> Outcome:
    """An attempt's outcome with the given calls and an empty reply."""
    return Outcome(reply="", ran=ran or [], waiting=waiting or [])


def test_every_task_in_the_file_is_valid_and_unique() -> None:
    """tasks.yaml loads, and no two tasks share an ID (it names the test and the results)."""
    tasks = load_tasks()

    assert len(tasks) >= 20
    assert len({task.id for task in tasks}) == len(tasks)


@pytest.mark.parametrize(
    ("expected", "actual", "matches"),
    [
        ("gym", "Gym with Rahul", True),
        ("1,240|1240", "Your bill is ₹1240", True),
        ("07:00", "7:00", False),
        ("1", [1, 3], True),
    ],
)
def test_text_matching_ignores_case_and_accepts_alternatives(
    expected: str, actual: object, matches: bool
) -> None:
    """Expected text is found inside the actual value; "a|b" means either."""
    assert text_matches(expected, actual) is matches


def test_a_write_waiting_for_approval_with_the_right_details_passes() -> None:
    """The expected call with matching arguments, waiting for the owner: no problems."""
    expect = Expectations(
        calls=[ExpectedCall(tool="google_calendar_add_event", args={"day": "2026-12-15"})],
        needs_approval=["google_calendar_add_event"],
    )

    assert check_calls(expect, outcome(waiting=[ADD_GYM]), WRITE_TOOLS) == []


def test_wrong_details_a_missing_call_and_a_forbidden_call_are_all_reported() -> None:
    """A wrong day, a write that ran unapproved, and a call that should not happen."""
    expect = Expectations(
        calls=[ExpectedCall(tool="google_calendar_add_event", args={"day": "2026-12-16"})],
        needs_approval=["google_calendar_add_event"],
        no_calls=["add_todo"],
    )
    todo = ToolCallRecord(tool="add_todo", arguments={"title": "gym"})

    problems = check_calls(expect, outcome(ran=[ADD_GYM, todo]), WRITE_TOOLS)

    assert problems[0].startswith("expected google_calendar_add_event({'day': '2026-12-16'})")
    assert problems[1:] == [
        "google_calendar_add_event was not waiting for approval",
        "add_todo must not be called",
        "google_calendar_add_event ran without approval",
        "add_todo ran without approval",
    ]


def test_a_read_only_task_fails_on_any_write() -> None:
    """no_writes: even a write that only waits for approval is a problem."""
    problems = check_calls(Expectations(no_writes=True), outcome(waiting=[ADD_GYM]), WRITE_TOOLS)

    assert problems == ["google_calendar_add_event changes things, but the task only reads"]


def test_reply_checks_need_the_words_and_a_question() -> None:
    """Missing words are listed; asks_question needs a question mark."""
    expect = Expectations(reply_mentions=["client call", "11"], asks_question=True)

    assert check_reply(expect, "You have a client call at 11. Anything else?") == []
    assert check_reply(expect, "You have a client call.") == [
        "reply does not mention '11'",
        "reply should ask the owner a question",
    ]


async def test_an_attempt_runs_grove_with_fake_google_and_never_approves_writes(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a scripted model: the calendar read runs, the add waits, the checks pass."""
    model = ScriptedChatModel(
        replies=[
            tool_call("google_calendar_events", {"start_date": "2026-12-15"}, "call-1"),
            tool_call("google_calendar_add_event", ADD_GYM.arguments, "call-2"),
        ]
    )
    task = EvalTask(
        id="calendar-add-morning",
        message="Add gym with Rahul tomorrow at 7am to my calendar",
        expect=Expectations(
            calls=[ExpectedCall(tool="google_calendar_add_event", args={"start_time": "07:00"})],
            needs_approval=["google_calendar_add_event"],
        ),
    )
    router = make_router(model, monkeypatch)

    async with open_eval_grove(database_session_factory, tmp_path, router, Tracer()) as grove:
        result = await grove.attempt(task, attempt=1)

    assert result.problems == []
    assert result.passed
    assert result.outcome is not None
    assert [call.tool for call in result.outcome.ran] == ["google_calendar_events"]
    assert [call.tool for call in result.outcome.waiting] == ["google_calendar_add_event"]
    # Grove saw the eval's "now" (Monday 14 Dec 2026) and the made-up owner, not real data.
    prompt = model.calls[0][0].content
    assert "Monday, 2026-12-14" in prompt
    assert "Sam" in prompt


async def test_a_reply_that_asks_when_passes_a_reminder_task(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No tool call and a question back: the "ask, don't invent a time" task passes."""
    model = ScriptedChatModel(replies=[AIMessage(content="Sure! When should I remind you?")])
    [task] = [task for task in load_tasks() if task.id == "reminder-asks-when"]
    router = make_router(model, monkeypatch)

    async with open_eval_grove(database_session_factory, tmp_path, router, Tracer()) as grove:
        result = await grove.attempt(task, attempt=1)

    assert result.passed, result.problems
