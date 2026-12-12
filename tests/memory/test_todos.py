"""Tests for the owner's to-do list, run against the test database."""

from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import ScheduleKind, TodoStatus, User
from grove.memory.conversations import ConversationStore
from grove.memory.schedules import ScheduleService
from grove.memory.todos import TodoService, format_todo, format_todos_section
from tests.fakes import TEST_CLOCK, TEST_NOW, TEST_TIMEZONE


@pytest.fixture
def todo_service(database_session_factory: async_sessionmaker[AsyncSession]) -> TodoService:
    """A TodoService on the test database, with the clock fixed at Thursday 12 Nov, 9pm."""
    return TodoService(database_session_factory, TEST_CLOCK)


@pytest.fixture
async def owner_id(database_session_factory: async_sessionmaker[AsyncSession]) -> int:
    """The ID of the owner user in the test database."""
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    return owner.id


async def test_a_day_is_saved_without_a_time(todo_service: TodoService, owner_id: int) -> None:
    """A day like Saturday is saved without a time; the words are kept as said."""
    todo = await todo_service.add(owner_id, "Buy dome mirrors", "Saturday")

    assert (todo.due_text, todo.due_on, todo.due_at) == ("Saturday", date(2026, 11, 14), None)
    assert format_todo(todo, TEST_CLOCK) == (
        f"#{todo.id} Buy dome mirrors (due: Saturday = Sat 14 Nov)"
    )


async def test_a_said_time_is_kept(todo_service: TodoService, owner_id: int) -> None:
    """A said time, like Friday 5pm, is kept."""
    todo = await todo_service.add(owner_id, "Send invoice", "Friday 5pm")

    assert format_todo(todo, TEST_CLOCK).endswith("(due: Friday 5pm = Fri 13 Nov, 05:00 PM)")


async def test_old_to_dos_are_marked_overdue(todo_service: TodoService, owner_id: int) -> None:
    """Two days later, Friday's to-do is overdue, so it is never read out as "today's"."""
    todo = await todo_service.add(owner_id, "Buy dome mirrors", "Friday")
    two_days_later = Clock(TEST_TIMEZONE, fixed_now=TEST_NOW + timedelta(days=2))

    assert format_todo(todo, two_days_later).endswith("(due: Friday = Fri 13 Nov, overdue)")


async def test_dated_to_dos_come_first(todo_service: TodoService, owner_id: int) -> None:
    """Soonest due first, then the undated ones in the order they were added."""
    await todo_service.add(owner_id, "Book train to Mohali")
    await todo_service.add(owner_id, "Buy dome mirrors", "Saturday")
    await todo_service.add(owner_id, "Send invoice", "Friday")

    todos = await todo_service.open_todos(owner_id)

    assert [todo.title for todo in todos] == [
        "Send invoice",
        "Buy dome mirrors",
        "Book train to Mohali",
    ]


async def test_done_and_dropped_leave_the_list(todo_service: TodoService, owner_id: int) -> None:
    """Done and dropped are different statuses; closing twice finds nothing."""
    first = await todo_service.add(owner_id, "Finish the demo site")
    second = await todo_service.add(owner_id, "Learn Rust")

    assert (await todo_service.complete(owner_id, first.id)).status == TodoStatus.DONE
    assert (await todo_service.drop(owner_id, second.id)).status == TodoStatus.DROPPED
    assert await todo_service.open_todos(owner_id) == []
    assert await todo_service.complete(owner_id, first.id) is None


async def test_closing_a_to_do_cancels_its_reminders(
    todo_service: TodoService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A reminder about a finished to-do would only be noise, so it is cancelled."""
    todo = await todo_service.add(owner_id, "Go to the gym")
    schedules = ScheduleService(database_session_factory, TEST_CLOCK)
    await schedules.add(owner_id, ScheduleKind.REMINDER, "Gym", "kal 7am", todo_id=todo.id)

    await todo_service.complete(owner_id, todo.id)

    assert await schedules.active(owner_id) == []


async def test_to_dos_of_another_user_cannot_be_closed(
    todo_service: TodoService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A to-do number belonging to someone else is treated as not found."""
    async with database_session_factory() as session:
        other_user = User(name="Someone else")
        session.add(other_user)
        await session.commit()
    todo = await todo_service.add(other_user.id, "Their to-do")

    assert await todo_service.complete(owner_id, todo.id) is None
    assert len(await todo_service.open_todos(other_user.id)) == 1


async def test_prompt_section(todo_service: TodoService, owner_id: int) -> None:
    """Open to-dos are listed with numbers; no to-dos means no section."""
    todo = await todo_service.add(owner_id, "Finish the demo site", "by Friday")

    section = format_todos_section([todo], TEST_CLOCK)

    assert f"- #{todo.id} Finish the demo site (due: by Friday = Fri 13 Nov)" in section
    assert "overdue" in section  # the intro explains overdue ones
    assert format_todos_section([], TEST_CLOCK) is None
