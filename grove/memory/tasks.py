"""TaskService: the owner's to-do list, so Grove can keep track of what they need to do.

Phase 4 extends the same `tasks` table so Grove can also work on tasks in the background.
"""

import re
from datetime import datetime, time

from dateparser.date import DateDataParser
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Task, TaskStatus

OPEN_TASK_LIMIT = 20
OPEN_TASKS_INTRO = (
    "Things your owner said they need to do and have not finished yet. Bring one up when it "
    "fits, e.g. ask how it is going."
)
# dateparser reads English only; these common Hinglish words are swapped in first.
HINGLISH_DAY_WORDS = {"aaj": "today", "kal": "tomorrow", "parso": "day after tomorrow"}
HINGLISH_DAY_PATTERN = re.compile(rf"\b({'|'.join(HINGLISH_DAY_WORDS)})\b", re.IGNORECASE)
# What dateparser says the text named: an exact time, a part of the day ("tonight"), or a day.
TIMED_PERIODS = {"time", "part_of_day"}
DAY_PERIOD = "day"
# A day without a time ("Saturday") is due that morning, so a reminder comes before the day.
DEFAULT_DUE_TIME = time(9, 0)
DUE_DATE_FORMAT = "%a %d %b"
DUE_TIME_FORMAT = "%H:%M"


def resolve_due(due: str, now: datetime) -> datetime | None:
    """Turn "Saturday" or "Friday 5pm" into a real date, or None if it is vague or past."""
    # Done in code, not by the LLM: small models got "next Friday" wrong.
    text = HINGLISH_DAY_PATTERN.sub(lambda match: HINGLISH_DAY_WORDS[match[1].lower()], due)
    parser = DateDataParser(
        languages=["en"],
        settings={
            "RELATIVE_BASE": now.replace(tzinfo=None),
            "PREFER_DATES_FROM": "future",
            "RETURN_TIME_AS_PERIOD": True,
        },
    )
    parsed = parser.get_date_data(text)
    # "next week" or "November" name no single day, so they get no date.
    if parsed.date_obj is None or parsed.period not in {*TIMED_PERIODS, DAY_PERIOD}:
        return None
    moment = parsed.date_obj
    if parsed.period == DAY_PERIOD:
        moment = datetime.combine(moment.date(), DEFAULT_DUE_TIME)
    moment = moment.replace(tzinfo=now.tzinfo)
    if moment.date() < now.date():
        return None
    return moment


def format_due_at(due_at: datetime, now: datetime) -> str:
    """Write a due time like "Sat 14 Nov" or "Fri 13 Nov 17:00", marking it if it has passed."""
    text = due_at.strftime(DUE_DATE_FORMAT)
    if due_at.time() != DEFAULT_DUE_TIME:
        text = f"{text} {due_at.strftime(DUE_TIME_FORMAT)}"
    if due_at < now:
        text = f"{text}, overdue"
    return text


def format_task(task: Task, clock: Clock) -> str:
    """Write one task as "#3 Finish the demo site (due: by Friday = Fri 13 Nov)"."""
    line = f"#{task.id} {task.title}"
    if not task.due:
        return line
    # The words as said stay visible, so a wrongly worked-out date is easy to spot.
    due = task.due
    if task.due_at is not None:
        due = f"{due} = {format_due_at(clock.local(task.due_at), clock.now())}"
    return f"{line} (due: {due})"


def format_open_tasks(tasks: list[Task], clock: Clock) -> str | None:
    """Write the open tasks as a prompt section, or None if there are none."""
    if not tasks:
        return None
    lines = [OPEN_TASKS_INTRO, "", "Open tasks:"]
    lines += [f"- {format_task(task, clock)}" for task in tasks]
    return "\n".join(lines)


class TaskService:
    """Adds, lists, and closes the owner's tasks."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        """Use the given factory for database sessions and the clock to work out due dates."""
        self._session_factory = session_factory
        self.clock = clock

    async def add_task(
        self,
        user_id: int,
        title: str,
        due: str | None = None,
        source_message_id: int | None = None,
    ) -> Task:
        """Save a new open task, with its due date worked out from what the owner said."""
        due_at = resolve_due(due, self.clock.now()) if due else None
        async with self._session_factory() as session:
            task = Task(
                user_id=user_id,
                title=title,
                due=due,
                due_at=due_at,
                source_message_id=source_message_id,
            )
            session.add(task)
            await session.commit()
            return task

    async def open_tasks(self, user_id: int, limit: int = OPEN_TASK_LIMIT) -> list[Task]:
        """Return the tasks that are still open, oldest first."""
        oldest_first = (
            select(Task)
            .where(Task.user_id == user_id, Task.status == TaskStatus.OPEN)
            .order_by(Task.id)
            .limit(limit)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(oldest_first)).all())

    async def complete_task(self, user_id: int, task_id: int) -> bool:
        """Mark an open task done; return False if the owner has no open task with that ID."""
        return await self._close(user_id, task_id, TaskStatus.DONE)

    async def cancel_task(self, user_id: int, task_id: int) -> bool:
        """Drop an open task; return False if the owner has no open task with that ID."""
        return await self._close(user_id, task_id, TaskStatus.CANCELLED)

    async def _close(self, user_id: int, task_id: int, status: TaskStatus) -> bool:
        """Move an open task to a closed status."""
        completed_at = func.now() if status == TaskStatus.DONE else None
        statement = (
            update(Task)
            # Only open tasks can be closed, so a task is never "done" twice.
            .where(Task.id == task_id, Task.user_id == user_id, Task.status == TaskStatus.OPEN)
            .values(status=status, completed_at=completed_at)
        )
        async with self._session_factory() as session:
            result = await session.execute(statement)
            await session.commit()
        return result.rowcount > 0
