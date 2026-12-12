"""Tests for the ToolRegistry: checked inputs, readable errors, and an audit row per call."""

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import AuditLogEntry, ToolAccess, ToolCallStatus
from grove.tools.builtin.basic import build_basic_tools
from grove.tools.registry import DuplicateToolError, Tool, ToolError, ToolRegistry
from tests.fakes import TEST_CLOCK


class GreetInput(BaseModel):
    """Input for the test tool."""

    name: str


async def greet(tool_input: GreetInput) -> str:
    """Greet someone, or fail for a name the test uses to trigger an error."""
    if tool_input.name == "nobody":
        raise ToolError("nobody is not a real name")
    return f"Hello, {tool_input.name}!"


GREET_TOOL = Tool(
    name="greet",
    description="Say hello to someone.",
    input_model=GreetInput,
    access=ToolAccess.READ,
    run=greet,
)


@pytest.fixture
def registry(database_session_factory: async_sessionmaker[AsyncSession]) -> ToolRegistry:
    """A registry with the greet tool, logging to the test database."""
    registry = ToolRegistry(database_session_factory)
    registry.register(GREET_TOOL)
    return registry


async def audit_rows(session: AsyncSession) -> list[AuditLogEntry]:
    """All audit log rows, oldest first."""
    return list((await session.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id))).all())


async def test_tool_call_runs_and_is_audited(
    registry: ToolRegistry, database_session: AsyncSession
) -> None:
    """A good call returns the tool's output and leaves one audit row with its details."""
    result = await registry.call("run-1", "greet", {"name": "Asha"})

    assert result.output == "Hello, Asha!"
    assert result.status == ToolCallStatus.OK
    [row] = await audit_rows(database_session)
    assert (row.run_id, row.tool_name, row.arguments, row.status) == (
        "run-1",
        "greet",
        {"name": "Asha"},
        ToolCallStatus.OK,
    )


@pytest.mark.parametrize(
    ("name", "arguments", "expected_error"),
    [
        ("greet", {}, "invalid input for greet"),
        ("greet", {"name": "nobody"}, "nobody is not a real name"),
        ("fly", {}, "no tool named 'fly'. Available tools: greet"),
    ],
)
async def test_problems_come_back_as_errors_and_are_audited(
    registry: ToolRegistry,
    database_session: AsyncSession,
    name: str,
    arguments: dict[str, object],
    expected_error: str,
) -> None:
    """Bad input, a failing tool, or an unknown tool give the model an error it can read."""
    result = await registry.call("run-1", name, arguments)

    assert result.status == ToolCallStatus.ERROR
    assert expected_error in result.output
    [row] = await audit_rows(database_session)
    assert row.status == ToolCallStatus.ERROR


def test_duplicate_tool_names_are_rejected(registry: ToolRegistry) -> None:
    """Two tools cannot share a name, or the model could not tell them apart."""
    with pytest.raises(DuplicateToolError, match="greet"):
        registry.register(GREET_TOOL)


async def test_current_time_tool_uses_the_owner_clock() -> None:
    """The built-in time tool reads the owner's clock."""
    [current_time] = build_basic_tools(TEST_CLOCK)

    output = await current_time.run(current_time.input_model())

    assert output == "Thursday, 2026-11-12, 09:00 PM IST"


class Counter:
    """A tool body that counts how often it really ran, and fails on request."""

    def __init__(self) -> None:
        """Start at zero."""
        self.runs = 0

    async def add_one(self, tool_input: GreetInput) -> str:
        """Count one run, or fail for the name "nobody"."""
        if tool_input.name == "nobody":
            raise ToolError("nobody is not a real name")
        self.runs += 1
        return f"Added {tool_input.name} (run {self.runs})"


def counting_tool(counter: Counter, access: ToolAccess) -> Tool:
    """A tool that changes something (or only reads), backed by the counter."""
    return Tool(
        name="add_name",
        description="Add a name to a list.",
        input_model=GreetInput,
        access=access,
        run=counter.add_one,
    )


async def test_a_changing_call_runs_once_when_its_run_is_retried(
    database_session_factory: async_sessionmaker[AsyncSession],
    database_session: AsyncSession,
) -> None:
    """The same run and call ID again gets the saved result; the tool does not run twice."""
    counter = Counter()
    registry = ToolRegistry(database_session_factory)
    registry.register(counting_tool(counter, ToolAccess.INTERNAL))

    first = await registry.call("run-1", "add_name", {"name": "Asha"}, call_id="call-a")
    retried = await registry.call("run-1", "add_name", {"name": "Asha"}, call_id="call-a")
    new_call = await registry.call("run-1", "add_name", {"name": "Asha"}, call_id="call-b")

    assert counter.runs == 2
    assert retried == first
    assert new_call.output == "Added Asha (run 2)"
    rows = await audit_rows(database_session)
    assert [row.call_key for row in rows] == ["run-1:call-a", "run-1:call-b"]


async def test_failed_or_read_only_calls_are_run_again(
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Only a call that succeeded and changed something is skipped on a retry."""
    reader_counter = Counter()
    readers = ToolRegistry(database_session_factory)
    readers.register(counting_tool(reader_counter, ToolAccess.READ))
    failing = ToolRegistry(database_session_factory)
    failing.register(counting_tool(Counter(), ToolAccess.WRITE))

    await readers.call("run-1", "add_name", {"name": "Asha"}, call_id="call-a")
    await readers.call("run-1", "add_name", {"name": "Asha"}, call_id="call-a")
    first_try = await failing.call("run-2", "add_name", {"name": "nobody"}, call_id="call-a")
    second_try = await failing.call("run-2", "add_name", {"name": "Ravi"}, call_id="call-a")

    assert reader_counter.runs == 2
    assert first_try.status == ToolCallStatus.ERROR
    assert second_try.output == "Added Ravi (run 1)"
