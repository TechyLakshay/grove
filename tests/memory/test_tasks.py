"""Tests for the owner's task list, run against the test database."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Task, TaskStatus, User
from grove.memory.conversations import ConversationStore
from grove.memory.tasks import (
    TaskService,
    format_open_tasks,
    format_reminder,
    format_task,
    resolve_due,
)
from tests.fakes import TEST_CLOCK, TEST_NOW, TEST_TIMEZONE


@pytest.fixture
def task_service(database_session_factory: async_sessionmaker[AsyncSession]) -> TaskService:
    """A TaskService on the test database, with the clock fixed at Thursday 12 Nov, 9pm."""
    return TaskService(database_session_factory, TEST_CLOCK)


def local_time(day: int, hour: int, minute: int = 0) -> datetime:
    """A time in November 2026 in the test timezone."""
    return datetime(2026, 11, day, hour, minute, tzinfo=TEST_TIMEZONE)


@pytest.mark.parametrize(
    ("due", "expected"),
    [
        ("Saturday", local_time(14, 9)),
        ("by 21 Nov", local_time(21, 9)),
        ("Friday 5pm", local_time(13, 17)),
        ("tomorrow morning", local_time(13, 9)),
        ("kal", local_time(13, 9)),
        ("parso", local_time(14, 9)),
        ("kal subah 7 baje", local_time(13, 7)),
        ("kal shaam 6 baje", local_time(13, 18)),
        ("raat 10 baje", local_time(12, 22)),
        ("tonight 10pm", local_time(12, 22)),
        ("today 11 pm", local_time(12, 23)),
        ("in 10 minutes", local_time(12, 21, 10)),
        ("kal 5.19 pm", local_time(13, 17, 19)),
        ("kal 9.30 baje", local_time(13, 9, 30)),
        ("kal subah 7:15", local_time(13, 7, 15)),
        ("raat 10.45 baje", local_time(12, 22, 45)),
        ("tomorrow at 7.05", local_time(13, 7, 5)),
        ("today 6 pm", None),
        ("next week", None),
        ("November", None),
        ("someday", None),
        ("yesterday", None),
    ],
)
def test_due_words_become_real_dates(due: str, expected: datetime | None) -> None:
    """Said on Thursday 12 Nov at 9pm: days get 9am, times are kept, vague or past get None."""
    assert resolve_due(due, TEST_NOW) == expected


async def test_new_task_gets_a_real_due_date(task_service: TaskService, owner_id: int) -> None:
    """The words are kept as said, and the worked-out date is saved next to them."""
    task = await task_service.add_task(owner_id, "Buy dome mirrors", due="Saturday")

    assert task.due == "Saturday"
    assert task.due_at == local_time(14, 9)


async def test_passed_due_date_is_marked_overdue(task_service: TaskService, owner_id: int) -> None:
    """Two days later, a task due Friday 5pm shows its date and that it is overdue."""
    task = await task_service.add_task(owner_id, "Send invoice", due="Friday 5pm")
    two_days_later = Clock(TEST_TIMEZONE, fixed_now=TEST_NOW + timedelta(days=2))

    assert format_task(task, two_days_later).endswith(
        "Send invoice (due: Friday 5pm = Fri 13 Nov 17:00, overdue)"
    )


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

    section = format_open_tasks([task], TEST_CLOCK)

    assert f"- #{task.id} Finish the demo site (due: by Friday = Fri 13 Nov)" in section
    assert format_open_tasks([], TEST_CLOCK) is None


async def set_due_at(
    database_session_factory: async_sessionmaker[AsyncSession], task_id: int, due_at: datetime
) -> None:
    """Move a task's due time (tests cannot wait for real time to pass)."""
    async with database_session_factory() as session:
        task = await session.get(Task, task_id)
        task.due_at = due_at
        await session.commit()


async def test_due_reminders_are_claimed_exactly_once(
    task_service: TaskService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A task due now is handed out once; future, very late, and finished tasks are not."""
    due_now = await task_service.add_task(owner_id, "Go to the gym", due="tomorrow")
    await task_service.add_task(owner_id, "Buy mirrors", due="Saturday")
    too_late = await task_service.add_task(owner_id, "Old call", due="tomorrow")
    finished = await task_service.add_task(owner_id, "Done thing", due="tomorrow")
    await set_due_at(database_session_factory, due_now.id, TEST_NOW - timedelta(minutes=1))
    await set_due_at(database_session_factory, too_late.id, TEST_NOW - timedelta(hours=7))
    await set_due_at(database_session_factory, finished.id, TEST_NOW - timedelta(minutes=1))
    await task_service.complete_task(owner_id, finished.id)

    first = await task_service.claim_due_reminders()
    second = await task_service.claim_due_reminders()

    assert [task.title for task in first] == ["Go to the gym"]
    assert second == []


def test_reminder_message_names_the_task_and_how_to_close_it() -> None:
    """The reminder says what is due and how to mark it done."""
    task = Task(id=7, title="Go to the gym", user_id=1)

    assert format_reminder(task) == (
        '⏰ Reminder: Go to the gym\n\nReply "done" when it\'s finished, or /done 7.'
    )
