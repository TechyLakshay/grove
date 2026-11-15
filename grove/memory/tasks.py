"""TaskService: the owner's to-do list, so Grove can keep track of what they need to do.

Phase 4 extends the same `tasks` table so Grove can also work on tasks in the background.
"""

import re
from datetime import datetime, time, timedelta

from dateparser.date import DateDataParser
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Task, TaskStatus

OPEN_TASK_LIMIT = 20
# Marks tasks Grove does itself, so the model does not treat them as the owner's to-dos.
SCHEDULED_ACTION_LABEL = "scheduled: Grove does this itself"
OPEN_TASKS_INTRO = (
    "Things your owner said they need to do and have not finished yet. Bring one up when it "
    "fits, e.g. ask how it is going."
)
# dateparser reads English only; these common Hinglish words are swapped in first.
HINGLISH_DAY_WORDS = {"aaj": "today", "kal": "tomorrow", "parso": "day after tomorrow"}
HINGLISH_DAY_PATTERN = re.compile(rf"\b({'|'.join(HINGLISH_DAY_WORDS)})\b", re.IGNORECASE)
# "7 baje" = "7 o'clock"; "subah 7" = "7 am"; "shaam 6" / "raat 9" = "6 pm" / "9 pm".
# Minutes may be given too: "9:30 baje", "subah 7:15".
BAJE_PATTERN = re.compile(r"\b(\d{1,2}(?::\d{2})?)\s*baje\b", re.IGNORECASE)
MORNING_PATTERN = re.compile(r"\bsubah\s+(\d{1,2}(?::\d{2})?)(?![:\d])", re.IGNORECASE)
EVENING_PATTERN = re.compile(r"\b(shaam|sham|raat)\s+(\d{1,2}(?::\d{2})?)(?![:\d])", re.IGNORECASE)
# "5.19 pm", "at 9.30", "9.30 baje": a dot used instead of a colon. Only next to "at", am/pm,
# or baje, so a date like "21.11" is left alone.
DOTTED_TIME_PATTERN = re.compile(
    r"(?<=\bat )(\d{1,2})\.([0-5]\d)\b|\b(\d{1,2})\.([0-5]\d)(?=\s*(?:am|pm|baje)\b)",
    re.IGNORECASE,
)
# "9pm", "9 pm", "10:30": dateparser keeps such a time but may still call the whole thing a
# "day" (e.g. "today 9pm"), so an explicit time in the text is trusted over its label.
EXPLICIT_TIME_PATTERN = re.compile(
    r"\b\d{1,2}(:\d{2})?\s*(am|pm)\b|\b\d{1,2}:\d{2}\b", re.IGNORECASE
)
# What dateparser says the text named: an exact time, a part of the day ("tonight"), or a day.
TIMED_PERIODS = {"time", "part_of_day"}
DAY_PERIOD = "day"
# A day without a time ("Saturday") is due that morning, so a reminder comes before the day.
DEFAULT_DUE_TIME = time(9, 0)
DUE_DATE_FORMAT = "%a %d %b"
DUE_TIME_FORMAT = "%H:%M"
# A reminder this late is skipped instead of sent (the moment has passed).
REMINDER_LATE_LIMIT = timedelta(hours=6)
REMINDER_TEXT = '⏰ Reminder: {title}\n\nReply "done" when it\'s finished, or /done {task_id}.'
SPOKEN_TIME_FORMAT = "%a %d %b, %I:%M %p"


def colon_time(match: re.Match[str]) -> str:
    """Write a matched dotted time ("5.19") with a colon ("5:19")."""
    hour = match[1] or match[3]
    minute = match[2] or match[4]
    return f"{hour}:{minute}"


def to_plain_english(due: str) -> str:
    """Rewrite Hinglish and awkward phrases dateparser misreads, e.g. "kal subah 7 baje"."""
    text = DOTTED_TIME_PATTERN.sub(colon_time, due)
    text = HINGLISH_DAY_PATTERN.sub(lambda match: HINGLISH_DAY_WORDS[match[1].lower()], text)
    text = BAJE_PATTERN.sub(r"\1", text)
    text = MORNING_PATTERN.sub(r"\1 am", text)
    return EVENING_PATTERN.sub(r"\2 pm", text)


def resolve_due(due: str, now: datetime) -> datetime | None:
    """Turn "Saturday" or "Friday 5pm" into a real date, or None if it is vague or past."""
    # Done in code, not by the LLM: small models got "next Friday" wrong.
    text = to_plain_english(due)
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
    has_time = parsed.period in TIMED_PERIODS or EXPLICIT_TIME_PATTERN.search(text) is not None
    moment = parsed.date_obj
    if not has_time:
        moment = datetime.combine(moment.date(), DEFAULT_DUE_TIME)
    moment = moment.replace(tzinfo=now.tzinfo)
    # A day already gone, or an exact time already past ("today 6 pm" said at 9 pm), would
    # only fire a reminder straight away.
    if moment.date() < now.date() or (has_time and moment < now):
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
    if task.instruction is not None:
        line = f"{line} [{SCHEDULED_ACTION_LABEL}]"
    if not task.due:
        return line
    # The words as said stay visible, so a wrongly worked-out date is easy to spot.
    due = task.due
    if task.due_at is not None:
        due = f"{due} = {format_due_at(clock.local(task.due_at), clock.now())}"
    return f"{line} (due: {due})"


def format_reminder(task: Task) -> str:
    """The message the owner gets when a task is due."""
    return REMINDER_TEXT.format(title=task.title, task_id=task.id)


def format_spoken_time(moment: datetime, clock: Clock) -> str:
    """A time as people say it, in the owner's timezone, e.g. "Fri 13 Nov, 06:00 PM"."""
    return clock.local(moment).strftime(SPOKEN_TIME_FORMAT)


def to_dos(tasks: list[Task]) -> list[Task]:
    """The tasks the owner does themselves (not jobs Grove runs)."""
    return [task for task in tasks if task.instruction is None]


def upcoming_reminders(tasks: list[Task]) -> list[Task]:
    """The owner's tasks that will still get a ⏰ reminder, soonest first."""
    waiting = [
        task for task in to_dos(tasks) if task.due_at is not None and task.reminded_at is None
    ]
    return sorted(waiting, key=lambda task: task.due_at)


def scheduled_actions(tasks: list[Task]) -> list[Task]:
    """The jobs Grove will run itself, soonest first."""
    jobs = [task for task in tasks if task.instruction is not None and task.due_at is not None]
    return sorted(jobs, key=lambda task: task.due_at)


def format_timed_task(task: Task, clock: Clock) -> str:
    """Write a reminder or job as "#5 Fri 13 Nov, 05:19 PM: Go to the gym"."""
    what = task.instruction or task.title
    return f"#{task.id} {format_spoken_time(task.due_at, clock)}: {what}"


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
        instruction: str | None = None,
    ) -> Task:
        """Save a new open task, with its due date worked out from what the owner said.

        With an instruction, it is a scheduled action: Grove does it when it is due.
        """
        due_at = resolve_due(due, self.clock.now()) if due else None
        async with self._session_factory() as session:
            task = Task(
                user_id=user_id,
                title=title,
                due=due,
                due_at=due_at,
                source_message_id=source_message_id,
                instruction=instruction,
            )
            session.add(task)
            await session.commit()
            return task

    async def claim_due_reminders(self) -> list[Task]:
        """Mark open tasks that are due now as reminded, and return them to be sent.

        One UPDATE claims them, so two workers (or a retry) can never remind twice.
        """
        now = self.clock.now()
        statement = (
            update(Task)
            .where(
                Task.status == TaskStatus.OPEN,
                Task.reminded_at.is_(None),
                Task.due_at <= now,
                # Reminders missed by hours (e.g. the worker was off) would only be noise.
                Task.due_at >= now - REMINDER_LATE_LIMIT,
            )
            .values(reminded_at=now)
            .returning(Task)
        )
        async with self._session_factory() as session:
            tasks = list((await session.scalars(statement)).all())
            await session.commit()
        return tasks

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
