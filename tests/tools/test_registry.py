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
