"""Planner tools: the owner's to-dos, reminders, and jobs Grove does at set times.

- add_todo / complete_todo / drop_todo: things the owner does themselves.
- set_reminder: the owner gets "⏰ Reminder: ..." at a time, once or repeating.
- schedule_action: Grove does something itself at a time ("send me a joke at 5:19").
- move_schedule / cancel_schedule: change or stop a reminder, job, or the morning brief.

These only change Grove's own lists, so they run without an approval prompt. Each one returns
exactly what happened (number, worked-out time), so the reply never has to guess.
"""

from collections.abc import Awaitable, Callable

from pydantic import BaseModel, Field

from grove.core.database import (
    MAX_DUE_LENGTH,
    MAX_INSTRUCTION_LENGTH,
    MAX_REPEAT_LENGTH,
    MAX_TASK_TITLE_LENGTH,
    Schedule,
    ScheduleKind,
    ToolAccess,
)
from grove.memory.schedules import ScheduleService, ScheduleTimeError, format_schedule
from grove.memory.todos import TodoService, format_todo
from grove.tools.registry import Tool, ToolError

GetOwnerId = Callable[[], Awaitable[int]]

ADD_TODO_DESCRIPTION = (
    "Add something the owner needs to do themselves to their to-do list. Use it when they ask, "
    'and also when they mention something they have to do ("I need to finish the demo by '
    'Friday"). Tell them it was added. A due date does not send a reminder; use set_reminder '
    "for that."
)
COMPLETE_TODO_DESCRIPTION = "Mark one of the owner's to-dos done, by its number."
DROP_TODO_DESCRIPTION = (
    "Remove a to-do the owner no longer needs (not done), by its number. To clear several, "
    "call it once per to-do."
)
SET_REMINDER_DESCRIPTION = (
    "Remind the owner at a time: they get '⏰ Reminder: ...' on Telegram. Use it when they ask "
    "to be reminded. For repeating reminders ('every day at 8', 'every Monday 9am', 'every 2 "
    "hours'), set repeat. Tell them the exact time it was set for."
)
SCHEDULE_ACTION_DESCRIPTION = (
    "Schedule something for Grove to DO at a time, once or repeating: 'send me a joke at 5:19', "
    "'every day at 7am tell me the weather in Mohali', 'weekdays 10pm summarise AI news'. At "
    "that time Grove carries out the instruction with its tools and sends the result. Use "
    "set_reminder instead when the owner only wants to be reminded to do something themselves."
)
MOVE_SCHEDULE_DESCRIPTION = (
    "Change the time of a reminder, scheduled job, or the morning brief, by its number (e.g. "
    "'move my brief to 7am'). Its repeat is kept unless a new one is given in 'when'."
)
CANCEL_SCHEDULE_DESCRIPTION = "Stop a reminder, scheduled job, or the morning brief, by its number."
WHEN_DESCRIPTION = "When, in the owner's words, e.g. 'today 6 pm', 'kal subah 7 baje', '8am'."
REPEAT_DESCRIPTION = (
    "Only for repeating: 'daily', 'weekdays', 'weekends', 'weekly', days like 'mon, thu', or "
    "'every 2 hours'. Leave empty for once."
)
TIME_HELP = (
    " Ask the owner for a clear time, like 'today 6 pm', 'in 30 minutes', or 'every day 8am'."
)
NO_TODO = "the owner has no open to-do #{todo_id}. Check the to-do list in your instructions."
NO_SCHEDULE = (
    "there is no active schedule #s{schedule_id}. Check the schedules in your instructions."
)


class AddTodoInput(BaseModel):
    """What the model passes to add_todo."""

    title: str = Field(min_length=1, max_length=MAX_TASK_TITLE_LENGTH, description="Short title.")
    due: str | None = Field(
        default=None, max_length=MAX_DUE_LENGTH, description="Due date as said, if any."
    )
    notes: str | None = Field(default=None, description="Extra details, if any.")


class TodoNumberInput(BaseModel):
    """A to-do's number."""

    todo_id: int = Field(description="The to-do's number, e.g. 12 for #12.")


class SetReminderInput(BaseModel):
    """What the model passes to set_reminder."""

    what: str = Field(
        min_length=1, max_length=MAX_TASK_TITLE_LENGTH, description="What to remind about."
    )
    when: str = Field(min_length=1, max_length=MAX_DUE_LENGTH, description=WHEN_DESCRIPTION)
    repeat: str | None = Field(
        default=None, max_length=MAX_REPEAT_LENGTH, description=REPEAT_DESCRIPTION
    )
    todo_id: int | None = Field(
        default=None, description="The to-do this reminder is about, if any."
    )


class ScheduleActionInput(BaseModel):
    """What the model passes to schedule_action."""

    instruction: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTION_LENGTH,
        description=(
            "What Grove should do at that time, as an instruction to Grove, "
            "e.g. 'tell the owner a fresh joke'."
        ),
    )
    when: str = Field(min_length=1, max_length=MAX_DUE_LENGTH, description=WHEN_DESCRIPTION)
    repeat: str | None = Field(
        default=None, max_length=MAX_REPEAT_LENGTH, description=REPEAT_DESCRIPTION
    )


class MoveScheduleInput(BaseModel):
    """What the model passes to move_schedule."""

    schedule_id: int = Field(description="The schedule's number, e.g. 4 for #s4.")
    when: str = Field(min_length=1, max_length=MAX_DUE_LENGTH, description=WHEN_DESCRIPTION)


class ScheduleNumberInput(BaseModel):
    """A schedule's number."""

    schedule_id: int = Field(description="The schedule's number, e.g. 4 for #s4.")


def short_title(text: str) -> str:
    """A title from a longer instruction, cut to fit the title column."""
    if len(text) <= MAX_TASK_TITLE_LENGTH:
        return text
    return text[: MAX_TASK_TITLE_LENGTH - 1] + "…"


def build_todo_tools(todo_service: TodoService, get_owner_id: GetOwnerId) -> list[Tool]:
    """Create the to-do tools."""
    clock = todo_service.clock

    async def add_todo(todo: AddTodoInput) -> str:
        """Add the to-do and say how it was saved."""
        saved = await todo_service.add(await get_owner_id(), todo.title, todo.due, todo.notes)
        return f"Added to-do {format_todo(saved, clock)}."

    async def complete_todo(number: TodoNumberInput) -> str:
        """Mark the to-do done."""
        todo = await todo_service.complete(await get_owner_id(), number.todo_id)
        if todo is None:
            raise ToolError(NO_TODO.format(todo_id=number.todo_id))
        return f"Marked done: #{todo.id} {todo.title}. Its reminders are cancelled."

    async def drop_todo(number: TodoNumberInput) -> str:
        """Drop the to-do."""
        todo = await todo_service.drop(await get_owner_id(), number.todo_id)
        if todo is None:
            raise ToolError(NO_TODO.format(todo_id=number.todo_id))
        return f"Dropped: #{todo.id} {todo.title}. Its reminders are cancelled."

    return [
        internal_tool("add_todo", ADD_TODO_DESCRIPTION, AddTodoInput, add_todo),
        internal_tool("complete_todo", COMPLETE_TODO_DESCRIPTION, TodoNumberInput, complete_todo),
        internal_tool("drop_todo", DROP_TODO_DESCRIPTION, TodoNumberInput, drop_todo),
    ]


class ScheduleTools:
    """The reminder and scheduled-job tools, sharing one schedule service."""

    def __init__(self, schedule_service: ScheduleService, get_owner_id: GetOwnerId) -> None:
        """Save schedules with the given service, for the owner."""
        self._service = schedule_service
        self._get_owner_id = get_owner_id

    def tools(self) -> list[Tool]:
        """The four schedule tools."""
        return [
            internal_tool(
                "set_reminder", SET_REMINDER_DESCRIPTION, SetReminderInput, self.set_reminder
            ),
            internal_tool(
                "schedule_action",
                SCHEDULE_ACTION_DESCRIPTION,
                ScheduleActionInput,
                self.schedule_action,
            ),
            internal_tool(
                "move_schedule", MOVE_SCHEDULE_DESCRIPTION, MoveScheduleInput, self.move_schedule
            ),
            internal_tool(
                "cancel_schedule",
                CANCEL_SCHEDULE_DESCRIPTION,
                ScheduleNumberInput,
                self.cancel_schedule,
            ),
        ]

    async def set_reminder(self, reminder: SetReminderInput) -> str:
        """Save the reminder."""
        schedule = await self._add(
            ScheduleKind.REMINDER,
            reminder.what,
            reminder.when,
            reminder.repeat,
            todo_id=reminder.todo_id,
        )
        return self._confirm("Reminder set:", schedule)

    async def schedule_action(self, action: ScheduleActionInput) -> str:
        """Save the job Grove will do."""
        schedule = await self._add(
            ScheduleKind.ACTION,
            short_title(action.instruction),
            action.when,
            action.repeat,
            instruction=action.instruction,
        )
        return self._confirm("Scheduled:", schedule)

    async def move_schedule(self, move: MoveScheduleInput) -> str:
        """Give the schedule a new time."""
        owner_id = await self._get_owner_id()
        try:
            schedule = await self._service.move(owner_id, move.schedule_id, move.when)
        except ScheduleTimeError as error:
            raise ToolError(f"{error}{TIME_HELP}") from error
        if schedule is None:
            raise ToolError(NO_SCHEDULE.format(schedule_id=move.schedule_id))
        return self._confirm("Moved:", schedule)

    async def cancel_schedule(self, number: ScheduleNumberInput) -> str:
        """Stop the schedule."""
        schedule = await self._service.cancel(await self._get_owner_id(), number.schedule_id)
        if schedule is None:
            raise ToolError(NO_SCHEDULE.format(schedule_id=number.schedule_id))
        return f"Cancelled #s{schedule.id}: {schedule.title}. It will not fire again."

    async def _add(
        self,
        kind: ScheduleKind,
        title: str,
        when: str,
        repeat: str | None,
        instruction: str | None = None,
        todo_id: int | None = None,
    ) -> Schedule:
        """Save a schedule, turning an unclear time into a message for the model."""
        owner_id = await self._get_owner_id()
        try:
            return await self._service.add(
                owner_id, kind, title, when, repeat, instruction, todo_id
            )
        except ScheduleTimeError as error:
            raise ToolError(f"{error}{TIME_HELP}") from error

    def _confirm(self, verb: str, schedule: Schedule) -> str:
        """What the model is told after a change, with the exact worked-out time."""
        line = format_schedule(schedule, self._service.clock)
        return f"{verb} {line}. Tell the owner this exact time."


def build_schedule_tools(schedule_service: ScheduleService, get_owner_id: GetOwnerId) -> list[Tool]:
    """Create the reminder and scheduled-job tools."""
    return ScheduleTools(schedule_service, get_owner_id).tools()


def internal_tool(
    name: str,
    description: str,
    input_model: type[BaseModel],
    run: Callable[[BaseModel], Awaitable[str]],
) -> Tool:
    """A tool that only changes Grove's own lists, so it runs without an approval prompt.

    Anything a scheduled action later does that changes the world (save a note, use a shop)
    still asks for approval when it runs.
    """
    return Tool(
        name=name,
        description=description,
        input_model=input_model,
        access=ToolAccess.INTERNAL,
        run=run,
    )
