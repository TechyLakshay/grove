"""Eval tasks (tasks.yaml) and the checks that decide whether an attempt passed.

No model and no database here: these are plain functions, tested in test_checks.py.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

TASKS_PATH = Path(__file__).parent / "tasks.yaml"


class ExpectedCall(BaseModel):
    """A tool call that must happen; each listed argument must contain the given text."""

    tool: str
    # Compared as text, case-insensitive; "a|b" accepts either.
    args: dict[str, str] = Field(default_factory=dict)


class Expectations(BaseModel):
    """What must (and must not) happen when Grove gets the task's message."""

    # Each must be called: run (reads), or waiting for the owner's approval (writes).
    calls: list[ExpectedCall] = Field(default_factory=list)
    # Write tools that must be waiting for approval, never already run.
    needs_approval: list[str] = Field(default_factory=list)
    # Tools that must not be called at all (run or waiting).
    no_calls: list[str] = Field(default_factory=list)
    # True: nothing that changes anything may be called (only reads).
    no_writes: bool = False
    # Each must appear in the reply, case-insensitive; "a|b" accepts either.
    reply_mentions: list[str] = Field(default_factory=list)
    # True: the reply must ask the owner something (contain a question mark).
    asks_question: bool = False
    # A yes/no question about the reply, answered by the model (for things rules can't check).
    judge: str | None = None


class EvalTask(BaseModel):
    """One test task: a message to Grove and what must happen."""

    id: str = Field(pattern=r"^[a-z0-9-]+$")
    message: str
    # To-dos the owner already has before the message (numbered 1, 2, ... in this order).
    setup_todos: list[str] = Field(default_factory=list)
    expect: Expectations
    # Share of attempts that must pass for the task to pass.
    min_pass_rate: float = Field(default=0.67, ge=0, le=1)


class ToolCallRecord(BaseModel):
    """One tool call from an attempt: its name and the arguments the model gave."""

    tool: str
    arguments: dict[str, Any]


class Outcome(BaseModel):
    """What Grove did: its reply, the tools that ran, and the writes waiting for approval."""

    reply: str
    ran: list[ToolCallRecord]
    waiting: list[ToolCallRecord]
    # What the attempt cost (0 when the model does not report tokens).
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class AttemptResult(BaseModel):
    """One attempt at a task: passed or not, and why not."""

    task_id: str
    attempt: int
    passed: bool
    problems: list[str]
    outcome: Outcome | None
    seconds: float


def load_tasks(path: Path = TASKS_PATH) -> list[EvalTask]:
    """Read and check the eval tasks."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [EvalTask.model_validate(task) for task in raw["tasks"]]


def text_matches(expected: str, actual: object) -> bool:
    """Whether `actual` contains `expected` (case-insensitive); "a|b" accepts either."""
    actual_text = str(actual).lower()
    return any(option.strip().lower() in actual_text for option in expected.split("|"))


def call_matches(expected: ExpectedCall, call: ToolCallRecord) -> bool:
    """Whether a tool call is the expected one, with every expected argument."""
    if call.tool != expected.tool:
        return False
    return all(
        name in call.arguments and text_matches(value, call.arguments[name])
        for name, value in expected.args.items()
    )


def check_calls(expect: Expectations, outcome: Outcome, write_tools: set[str]) -> list[str]:
    """Problems with the tool calls: missing, forbidden, or a write that ran unapproved."""
    every_call = outcome.ran + outcome.waiting
    called = {call.tool for call in every_call}
    problems = [
        f"expected {expected.tool}({expected.args}); calls were {describe_calls(every_call)}"
        for expected in expect.calls
        if not any(call_matches(expected, call) for call in every_call)
    ]
    waiting = {call.tool for call in outcome.waiting}
    problems += [
        f"{tool} was not waiting for approval"
        for tool in expect.needs_approval
        if tool not in waiting
    ]
    problems += [f"{tool} must not be called" for tool in expect.no_calls if tool in called]
    if expect.no_writes:
        problems += [
            f"{tool} changes things, but the task only reads"
            for tool in sorted(called & write_tools)
        ]
    problems += [
        f"{call.tool} ran without approval" for call in outcome.ran if call.tool in write_tools
    ]
    return problems


def check_reply(expect: Expectations, reply: str) -> list[str]:
    """Problems with the reply text: missing words, or no question when one was needed."""
    problems = [
        f"reply does not mention {expected!r}"
        for expected in expect.reply_mentions
        if not text_matches(expected, reply)
    ]
    if expect.asks_question and "?" not in reply:
        problems.append("reply should ask the owner a question")
    return problems


def describe_calls(calls: Sequence[ToolCallRecord]) -> str:
    """Tool calls as short text for a failure message."""
    return ", ".join(f"{call.tool}({call.arguments})" for call in calls) or "none"
