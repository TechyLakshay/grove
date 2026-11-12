"""Tests for the owner's task list, run against the test database."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import TaskStatus, User
from grove.memory.conversations import ConversationStore
from grove.memory.tasks import TaskService, format_open_tasks


@pytest.fixture
def task_service(database_session_factory: async_sessionmaker[AsyncSession]) -> TaskService:
    """A TaskService on the test database."""
    return TaskService(database_session_factory)


@pytest.fixture
async def owner_id(database_session_factory: async_sessionmaker[AsyncSession]) -> int:
    """The ID of the owner user in the test database."""
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    return owner.id


async def test_new_tasks_are_open_in_order(task_service: TaskService, owner_id: int) -> None:
    """Added tasks are listed oldest first, with the due date as said."""
    await task_service.add_task(owner_id, "Finish the demo site", due="by Friday")
    await task_service.add_task(owner_id, "Book train to Mohali")

    tasks = await task_service.open_tasks(owner_id)

    assert [(task.title, task.due, task.status) for task in tasks] == [
        ("Finish the demo site", "by Friday", TaskStatus.OPEN),
        ("Book train to Mohali", None, TaskStatus.OPEN),
    ]


async def test_done_task_leaves_the_open_list(task_service: TaskService, owner_id: int) -> None:
    """A finished task is no longer open, and finishing it twice reports nothing to do."""
    task = await task_service.add_task(owner_id, "Finish the demo site")

    assert await task_service.complete_task(owner_id, task.id)
    assert await task_service.open_tasks(owner_id) == []
    assert not await task_service.complete_task(owner_id, task.id)


async def test_cancelled_task_leaves_the_open_list(
    task_service: TaskService, owner_id: int
) -> None:
    """A dropped task is no longer open."""
    task = await task_service.add_task(owner_id, "Learn Rust")

    assert await task_service.cancel_task(owner_id, task.id)
    assert await task_service.open_tasks(owner_id) == []


async def test_tasks_of_another_user_cannot_be_closed(
    task_service: TaskService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A task ID belonging to someone else is treated as not found."""
    async with database_session_factory() as session:
        other_user = User(name="Someone else")
        session.add(other_user)
        await session.commit()
    task = await task_service.add_task(other_user.id, "Their task")

    assert not await task_service.complete_task(owner_id, task.id)
    assert len(await task_service.open_tasks(other_user.id)) == 1


async def test_open_tasks_prompt_section(task_service: TaskService, owner_id: int) -> None:
    """Open tasks are written with their number and due date; no tasks means no section."""
    task = await task_service.add_task(owner_id, "Finish the demo site", due="by Friday")

    section = format_open_tasks([task])

    assert f"- #{task.id} Finish the demo site (due: by Friday)" in section
    assert format_open_tasks([]) is None
