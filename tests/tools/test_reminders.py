"""Tests for the set_reminder tool: reminders become tasks with an exact due time."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import ToolAccess, ToolCallStatus
from grove.memory.conversations import ConversationStore
from grove.memory.tasks import TaskService
from grove.tools.builtin.reminders import build_reminder_tools
from grove.tools.registry import ToolRegistry
from tests.fakes import TEST_CLOCK


@pytest.fixture
def registry(database_session_factory: async_sessionmaker[AsyncSession]) -> ToolRegistry:
    """A registry with the reminder tool, saving tasks for the test owner."""
    store = ConversationStore(database_session_factory)

    async def owner_id() -> int:
        """The test owner's ID."""
        return (await store.get_or_create_owner()).id

    registry = ToolRegistry(database_session_factory)
    task_service = TaskService(database_session_factory, TEST_CLOCK)
    for tool in build_reminder_tools(task_service, owner_id):
        registry.register(tool)
    return registry


async def test_reminder_is_saved_with_the_exact_time(
    registry: ToolRegistry, database_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Said at 9 pm on Thursday: "kal subah 7 baje" is Friday 7 am, and the model is told so."""
    arguments = {"what": "Gym", "when": "kal subah 7 baje"}

    result = await registry.call("chat-1", "set_reminder", arguments)

    assert result.status == ToolCallStatus.OK
    assert result.output == (
        "Reminder set: Gym, at Fri 13 Nov, 07:00 AM. The owner gets a Telegram message then."
    )
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    [task] = await TaskService(database_session_factory, TEST_CLOCK).open_tasks(owner.id)
    assert (task.title, task.due) == ("Gym", "kal subah 7 baje")


@pytest.mark.parametrize("when", ["someday", "today 6 pm", "next week"])
async def test_unclear_or_past_times_ask_for_a_clear_time(
    registry: ToolRegistry, when: str
) -> None:
    """A vague or already-past time saves nothing and asks for a clear time."""
    result = await registry.call("chat-1", "set_reminder", {"what": "Gym", "when": when})

    assert result.status == ToolCallStatus.ERROR
    assert "Ask the owner for a clear time" in result.output


def test_reminders_change_only_groves_own_data(registry: ToolRegistry) -> None:
    """Setting a reminder needs no approval prompt: it is internal, not a write to the world."""
    assert registry.find("set_reminder").access == ToolAccess.INTERNAL
    assert registry.find("schedule_action").access == ToolAccess.INTERNAL


async def test_scheduled_action_keeps_the_instruction_for_later(
    registry: ToolRegistry, database_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Asking for a joke "kal 5.19 pm" saves what Grove should do, at 17:19 tomorrow."""
    arguments = {"instruction": "Tell the owner a fresh joke.", "when": "kal 5.19 pm"}

    result = await registry.call("chat-1", "schedule_action", arguments)

    assert result.status == ToolCallStatus.OK
    assert result.output.startswith("Scheduled for Fri 13 Nov, 05:19 PM: Grove will Tell")
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    [task] = await TaskService(database_session_factory, TEST_CLOCK).open_tasks(owner.id)
    assert task.instruction == "Tell the owner a fresh joke."
