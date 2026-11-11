"""TaskService: the owner's to-do list, so Grove can keep track of what they need to do.

Phase 4 extends the same `tasks` table so Grove can also work on tasks in the background.
"""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import Task, TaskStatus

OPEN_TASK_LIMIT = 20
OPEN_TASKS_INTRO = (
    "Things your owner said they need to do and have not finished yet. Bring one up when it "
    "fits, e.g. ask how it is going."
)


def format_task(task: Task) -> str:
    """Write one task as "#3 Finish the demo site (due: by Friday)"."""
    line = f"#{task.id} {task.title}"
    if task.due:
        line = f"{line} (due: {task.due})"
    return line


def format_open_tasks(tasks: list[Task]) -> str | None:
    """Write the open tasks as a prompt section, or None if there are none."""
    if not tasks:
        return None
    lines = [OPEN_TASKS_INTRO, "", "Open tasks:"]
    lines += [f"- {format_task(task)}" for task in tasks]
    return "\n".join(lines)


class TaskService:
    """Adds, lists, and closes the owner's tasks."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Use the given factory to open a short database session for each operation."""
        self._session_factory = session_factory

    async def add_task(
        self,
        user_id: int,
        title: str,
        due: str | None = None,
        source_message_id: int | None = None,
    ) -> Task:
        """Save a new open task."""
        async with self._session_factory() as session:
            task = Task(user_id=user_id, title=title, due=due, source_message_id=source_message_id)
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
