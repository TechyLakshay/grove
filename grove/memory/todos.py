"""TodoService: things the owner needs to do themselves, tracked until done or dropped.

Only the chat tools change to-dos (in the reply the owner sees), never the background memory
extractor, so the list never changes silently. A due date never sends anything by itself;
reminders are schedules (see schedules.py).
"""

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Schedule, ScheduleStatus, Todo, TodoStatus
from grove.memory.dates import format_spoken_day, format_spoken_time, parse_due

OPEN_TODO_LIMIT = 30
CLOSED_TODO_LIMIT = 50
TODOS_INTRO = (
    'Things your owner said they need to do and have not finished. "overdue" ones are not '
    "today's: ask once whether they are still needed, instead of listing them as due today."
)


def format_due(todo: Todo, clock: Clock) -> str | None:
    """The due part of a to-do: "by Friday = Fri 13 Nov", marked when overdue."""
    if not todo.due_text:
        return None
    # The words as said stay visible, so a wrongly worked-out date is easy to spot.
    if todo.due_on is None:
        return todo.due_text
    now = clock.now()
    if todo.due_at is not None:
        when = format_spoken_time(clock.local(todo.due_at))
        overdue = todo.due_at < now
    else:
        when = format_spoken_day(todo.due_on)
        overdue = todo.due_on < now.date()
    text = f"{todo.due_text} = {when}"
    return f"{text}, overdue" if overdue else text


def format_todo(todo: Todo, clock: Clock) -> str:
    """Write one to-do as "#3 Finish the demo site (due: by Friday = Fri 13 Nov)"."""
    line = f"#{todo.id} {todo.title}"
    due = format_due(todo, clock)
    return f"{line} (due: {due})" if due else line


def format_todos_section(todos: list[Todo], clock: Clock) -> str | None:
    """The to-dos as a prompt section, or None if there are none."""
    if not todos:
        return None
    lines = [TODOS_INTRO, "", "Open to-dos:"]
    lines += [f"- {format_todo(todo, clock)}" for todo in todos]
    return "\n".join(lines)


class TodoService:
    """Adds, lists, and closes the owner's to-dos."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        """Use the given factory for database sessions and the clock to work out due dates."""
        self._session_factory = session_factory
        self.clock = clock

    async def add(
        self,
        user_id: int,
        title: str,
        due_text: str | None = None,
        notes: str | None = None,
        source_message_id: int | None = None,
    ) -> Todo:
        """Save a new open to-do, with its due date worked out from what the owner said."""
        due = parse_due(due_text, self.clock.now()) if due_text else None
        due_at: datetime | None = None
        if due is not None and due.has_time:
            due_at = due.moment
        async with self._session_factory() as session:
            todo = Todo(
                user_id=user_id,
                title=title,
                notes=notes,
                due_text=due_text,
                due_on=due.moment.date() if due else None,
                due_at=due_at,
                source_message_id=source_message_id,
            )
            session.add(todo)
            await session.commit()
            return todo

    async def open_todos(self, user_id: int, limit: int = OPEN_TODO_LIMIT) -> list[Todo]:
        """The open to-dos: dated ones soonest first, then the rest oldest first."""
        statement = (
            select(Todo)
            .where(Todo.user_id == user_id, Todo.status == TodoStatus.OPEN)
            .order_by(Todo.due_on.asc().nulls_last(), Todo.due_at.asc().nulls_last(), Todo.id)
            .limit(limit)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def closed_todos(self, user_id: int, limit: int = CLOSED_TODO_LIMIT) -> list[Todo]:
        """Done and dropped to-dos, most recently closed first."""
        statement = (
            select(Todo)
            .where(Todo.user_id == user_id, Todo.status != TodoStatus.OPEN)
            .order_by(Todo.closed_at.desc().nulls_last(), Todo.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def move(self, user_id: int, todo_id: int, due_text: str) -> Todo | None:
        """Give an open to-do a new due date; None if there is no such open to-do."""
        due = parse_due(due_text, self.clock.now())
        due_at = due.moment if due is not None and due.has_time else None
        statement = (
            update(Todo)
            .where(Todo.id == todo_id, Todo.user_id == user_id, Todo.status == TodoStatus.OPEN)
            .values(
                due_text=due_text,
                due_on=due.moment.date() if due else None,
                due_at=due_at,
            )
            .returning(Todo)
        )
        async with self._session_factory() as session:
            todo = (await session.scalars(statement)).one_or_none()
            await session.commit()
        return todo

    async def complete(self, user_id: int, todo_id: int) -> Todo | None:
        """Mark an open to-do done; None if the owner has no open to-do with that number."""
        return await self._close(user_id, todo_id, TodoStatus.DONE)

    async def drop(self, user_id: int, todo_id: int) -> Todo | None:
        """Drop an open to-do without doing it; None if there is no such open to-do."""
        return await self._close(user_id, todo_id, TodoStatus.DROPPED)

    async def _close(self, user_id: int, todo_id: int, status: TodoStatus) -> Todo | None:
        """Close an open to-do and cancel its reminders (they are no longer useful)."""
        close_todo = (
            update(Todo)
            # Only open to-dos can be closed, so one is never "done" twice.
            .where(Todo.id == todo_id, Todo.user_id == user_id, Todo.status == TodoStatus.OPEN)
            .values(status=status, closed_at=func.now())
            .returning(Todo)
        )
        cancel_reminders = (
            update(Schedule)
            .where(Schedule.todo_id == todo_id, Schedule.status == ScheduleStatus.ACTIVE)
            .values(status=ScheduleStatus.CANCELLED)
        )
        async with self._session_factory() as session:
            todo = (await session.scalars(close_todo)).one_or_none()
            if todo is not None:
                await session.execute(cancel_reminders)
            await session.commit()
        return todo
