"""Planner tools: the owner's to-dos, reminders, and jobs Grove does at set times.

- add_todo / move_todo / complete_todo / drop_todo: things the owner does themselves.
- set_reminder: the owner gets "⏰ Reminder: ..." at a time, once or repeating.
- schedule_action: Grove does something itself at a time ("send me a joke at 5:19").
- add_goal: Grove keeps working on something and speaks up when there is news.
- add_trigger: Grove tells the owner when something happens in an app; no clock time.
- pause_schedule: put a repeating one or a trigger on hold, or resume it.
- move_schedule / cancel_schedule: change or stop reminders, jobs, or the morning brief.

These only change Grove's own lists, so they run without an approval prompt. Each one returns
exactly what happened (number, worked-out time), so the reply never has to guess.
Tools that change existing items take several numbers at once: every tool call is another
slow model round trip, so "move 16, 17 and 18 to today" should be one call, not three.
"""

from collections.abc import Awaitable, Callable, Collection
from typing import Literal

from pydantic import BaseModel, Field

from grove.core.database import (
    MAX_DUE_LENGTH,
    MAX_INSTRUCTION_LENGTH,
    MAX_REPEAT_LENGTH,
    MAX_TARGET_LENGTH,
    MAX_TASK_TITLE_LENGTH,
    Schedule,
    ScheduleKind,
    Todo,
    ToolAccess,
)
from grove.memory.schedules import (
    ScheduleService,
    ScheduleTimeError,
    TriggerTimeError,
    format_schedule,
)
from grove.memory.todos import TodoService, format_todo
from grove.tools.registry import Tool, ToolError, tool_context_if_any

GetOwnerId = Callable[[], Awaitable[int]]
CloseTodo = Callable[[int, int], Awaitable[Todo | None]]

ADD_TODO_DESCRIPTION = (
    "Add something the owner needs to do themselves to their to-do list. Use it when they ask, "
    'and also when they mention something they have to do ("I need to finish the demo by '
    'Friday"). Tell them it was added. A due date does not send a reminder; use set_reminder '
    "for that."
)
MOVE_TODO_DESCRIPTION = (
    "Change the due date of one or more to-dos, by their numbers, in one call (e.g. 'these are "
    "for today, not tomorrow'). Never drop and re-add a to-do to change its date."
)
COMPLETE_TODO_DESCRIPTION = "Mark one or more of the owner's to-dos done, by their numbers."
DROP_TODO_DESCRIPTION = (
    "Remove to-dos the owner no longer needs (not done), by their numbers. Clear several in "
    "one call."
)
SET_REMINDER_DESCRIPTION = (
    "Remind the owner to do something at a time, once or repeating. Tell them the exact time "
    "it was set for. Only use a time the owner said; if they didn't say when, ask first."
)
SCHEDULE_ACTION_DESCRIPTION = (
    "Schedule something for Grove to DO at a time, once or repeating ('every day at 7am tell "
    "me the weather'): Grove then carries out the instruction and sends the result. For the "
    "owner doing something themselves, use set_reminder. Only use a time the owner said; if "
    "they didn't say when, ask first."
)
ADD_GOAL_DESCRIPTION = (
    "Keep working on something for the owner until it is reached: 'track my job applications', "
    "'tell me when the price is under 60k'. Grove works on it at each run, remembers what it "
    "found, and messages only when there is news. For the same message every time (weather, a "
    "joke), use schedule_action. If they didn't say how often, ask or suggest once a day."
)
ADD_TRIGGER_DESCRIPTION = (
    "Tell the owner as soon as something happens in Gmail, Google Calendar or GitHub: 'when an "
    "urgent email comes', 'if a meeting moves', 'when CI fails'. Grove watches all the time, so "
    "never ask for a time or how often. Not for apps other than these."
)
PAUSE_SCHEDULE_DESCRIPTION = (
    "Put repeating reminders, jobs, goals or triggers on hold, or resume paused ones, by their "
    "numbers."
)
MOVE_SCHEDULE_DESCRIPTION = (
    "Change the time of reminders, scheduled jobs, or the morning brief, by their numbers (e.g. "
    "'move my brief to 7am'). Several numbers move to the same time in one call. A repeat is "
    "kept unless a new one is given in 'when'."
)
CANCEL_SCHEDULE_DESCRIPTION = (
    "Stop reminders, jobs, goals, triggers or the morning brief, by their numbers, in one call."
)
WHEN_DESCRIPTION = "When, in the owner's own words, e.g. 'today 6 pm', 'kal subah 7 baje'."
REPEAT_DESCRIPTION = (
    "Only if repeating: 'daily', 'weekdays', 'weekly', 'mon, thu', 'every 2 hours'."
)
TIME_HELP = (
    " Ask the owner for a clear time, like 'today 6 pm', 'in 30 minutes', or 'every day 8am'."
)
# Enough for "clear all of these", few enough that one bad call cannot touch everything.
MAX_ITEMS_PER_CALL = 30
NO_TODOS = "the owner has no open to-do {numbers}. Check the to-do list in your instructions."
NO_SCHEDULES = "there is no active schedule {numbers}. Check the schedules in your instructions."
NOTHING_TO_PAUSE = (
    "nothing to change for {numbers}: only active triggers and repeating schedules can be "
    "paused, and only paused ones resumed."
)
APP_NOT_WATCHABLE = "{app} is not connected right now, so it can't be watched. Tell the owner."
NO_CI_NOTE = " Without a repo, only pull requests and issues that involve the owner; no CI runs."
NOT_FOUND_NOTE = "Not found (nothing changed): {numbers}."


class AddTodoInput(BaseModel):
    """What the model passes to add_todo."""

    title: str = Field(min_length=1, max_length=MAX_TASK_TITLE_LENGTH, description="Short title.")
    due: str | None = Field(
        default=None, max_length=MAX_DUE_LENGTH, description="Due date as said, if any."
    )
    notes: str | None = Field(default=None, description="Extra details, if any.")


class TodoNumbersInput(BaseModel):
    """One or more to-do numbers."""

    todo_ids: list[int] = Field(
        min_length=1,
        max_length=MAX_ITEMS_PER_CALL,
        description="The to-dos' numbers, e.g. [12] for #12, or [16, 17] for several.",
    )


class MoveTodoInput(TodoNumbersInput):
    """What the model passes to move_todo."""

    due: str = Field(
        min_length=1, max_length=MAX_DUE_LENGTH, description="The new due date, as said."
    )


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
        description="What Grove should do then, e.g. 'tell the owner a fresh joke'.",
    )
    when: str = Field(min_length=1, max_length=MAX_DUE_LENGTH, description=WHEN_DESCRIPTION)
    repeat: str | None = Field(
        default=None, max_length=MAX_REPEAT_LENGTH, description=REPEAT_DESCRIPTION
    )


class ScheduleNumbersInput(BaseModel):
    """One or more schedule numbers."""

    schedule_ids: list[int] = Field(
        min_length=1,
        max_length=MAX_ITEMS_PER_CALL,
        description="The schedules' numbers, e.g. [4] for #s4, or [2, 3] for several.",
    )


class MoveScheduleInput(ScheduleNumbersInput):
    """What the model passes to move_schedule."""

    when: str = Field(min_length=1, max_length=MAX_DUE_LENGTH, description=WHEN_DESCRIPTION)


class AddGoalInput(BaseModel):
    """What the model passes to add_goal."""

    goal: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTION_LENGTH,
        description="What to work on, what counts as news, and when it is reached.",
    )
    title: str = Field(min_length=1, max_length=MAX_TASK_TITLE_LENGTH, description="Short name.")
    when: str = Field(
        min_length=1, max_length=MAX_DUE_LENGTH, description="How often, e.g. 'every day at 9am'."
    )
    until: str | None = Field(
        default=None, max_length=MAX_DUE_LENGTH, description="Last day, only if the owner said one."
    )


class AddTriggerInput(BaseModel):
    """What the model passes to add_trigger."""

    app: Literal["gmail", "calendar", "github"]
    what: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTION_LENGTH,
        description="What must happen, as the owner said it: 'an urgent email arrives'.",
    )
    title: str = Field(min_length=1, max_length=MAX_TASK_TITLE_LENGTH, description="Short name.")
    starts: str | None = Field(
        default=None,
        max_length=MAX_DUE_LENGTH,
        description="First day, only if not now, e.g. 'next friday'.",
    )
    until: str | None = Field(
        default=None,
        max_length=MAX_DUE_LENGTH,
        description="Last day, only if they gave one. 'For next Friday' is that one day: give "
        "it as starts AND until.",
    )
    repo: str | None = Field(
        default=None,
        max_length=MAX_TARGET_LENGTH,
        pattern=r"^[\w.-]+/[\w.-]+$",
        description="GitHub only: 'owner/name'. Needed for CI runs.",
    )


class PauseScheduleInput(ScheduleNumbersInput):
    """What the model passes to pause_schedule."""

    paused: bool = Field(default=True, description="true to pause, false to resume.")


def short_title(text: str) -> str:
    """A title from a longer instruction, cut to fit the title column."""
    if len(text) <= MAX_TASK_TITLE_LENGTH:
        return text
    return text[: MAX_TASK_TITLE_LENGTH - 1] + "…"


def current_conversation_id() -> int | None:
    """The chat the current call was asked in, so its results are delivered back there."""
    context = tool_context_if_any()
    return context.conversation_id if context is not None else None


def report_changes(changed: list[str], missing: list[str], not_found_message: str) -> str:
    """One line per changed item, plus the numbers that were not found.

    Only when nothing at all changed is it an error, so one wrong number in a list does not
    hide the changes that did happen.
    """
    numbers = ", ".join(missing)
    if not changed:
        raise ToolError(not_found_message.format(numbers=numbers))
    if missing:
        changed = [*changed, NOT_FOUND_NOTE.format(numbers=numbers)]
    return "\n".join(changed)


class TodoTools:
    """The to-do tools, sharing one to-do service."""

    def __init__(self, todo_service: TodoService, get_owner_id: GetOwnerId) -> None:
        """Change to-dos with the given service, for the owner."""
        self._service = todo_service
        self._get_owner_id = get_owner_id

    def tools(self) -> list[Tool]:
        """The four to-do tools."""
        return [
            internal_tool("add_todo", ADD_TODO_DESCRIPTION, AddTodoInput, self.add_todo),
            internal_tool("move_todo", MOVE_TODO_DESCRIPTION, MoveTodoInput, self.move_todo),
            internal_tool(
                "complete_todo", COMPLETE_TODO_DESCRIPTION, TodoNumbersInput, self.complete_todo
            ),
            internal_tool("drop_todo", DROP_TODO_DESCRIPTION, TodoNumbersInput, self.drop_todo),
        ]

    async def add_todo(self, todo: AddTodoInput) -> str:
        """Add the to-do and say how it was saved."""
        owner_id = await self._get_owner_id()
        saved = await self._service.add(owner_id, todo.title, todo.due, todo.notes)
        return f"Added to-do {format_todo(saved, self._service.clock)}."

    async def move_todo(self, move: MoveTodoInput) -> str:
        """Give the to-dos their new due date."""
        owner_id = await self._get_owner_id()
        changed: list[str] = []
        missing: list[str] = []
        for todo_id in move.todo_ids:
            todo = await self._service.move(owner_id, todo_id, move.due)
            if todo is None:
                missing.append(f"#{todo_id}")
            else:
                changed.append(f"Moved: {format_todo(todo, self._service.clock)}")
        return report_changes(changed, missing, NO_TODOS)

    async def complete_todo(self, numbers: TodoNumbersInput) -> str:
        """Mark the to-dos done."""
        return await self._close(numbers, self._service.complete, "Marked done")

    async def drop_todo(self, numbers: TodoNumbersInput) -> str:
        """Drop the to-dos."""
        return await self._close(numbers, self._service.drop, "Dropped")

    async def _close(self, numbers: TodoNumbersInput, close: CloseTodo, verb: str) -> str:
        """Close each to-do with `close` and report what happened."""
        owner_id = await self._get_owner_id()
        changed: list[str] = []
        missing: list[str] = []
        for todo_id in numbers.todo_ids:
            todo = await close(owner_id, todo_id)
            if todo is None:
                missing.append(f"#{todo_id}")
            else:
                changed.append(f"{verb}: #{todo.id} {todo.title}. Its reminders are cancelled.")
        return report_changes(changed, missing, NO_TODOS)


def build_todo_tools(todo_service: TodoService, get_owner_id: GetOwnerId) -> list[Tool]:
    """Create the to-do tools."""
    return TodoTools(todo_service, get_owner_id).tools()


class ScheduleTools:
    """The reminder and scheduled-job tools, sharing one schedule service."""

    def __init__(
        self,
        schedule_service: ScheduleService,
        get_owner_id: GetOwnerId,
        watchable_apps: Collection[str],
    ) -> None:
        """Save schedules with the given service, for the owner."""
        self._service = schedule_service
        self._get_owner_id = get_owner_id
        self._watchable_apps = watchable_apps

    def tools(self) -> list[Tool]:
        """The schedule and goal tools."""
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
            internal_tool("add_goal", ADD_GOAL_DESCRIPTION, AddGoalInput, self.add_goal),
            internal_tool(
                "add_trigger", ADD_TRIGGER_DESCRIPTION, AddTriggerInput, self.add_trigger
            ),
            internal_tool(
                "pause_schedule",
                PAUSE_SCHEDULE_DESCRIPTION,
                PauseScheduleInput,
                self.pause_schedule,
            ),
            internal_tool(
                "move_schedule", MOVE_SCHEDULE_DESCRIPTION, MoveScheduleInput, self.move_schedule
            ),
            internal_tool(
                "cancel_schedule",
                CANCEL_SCHEDULE_DESCRIPTION,
                ScheduleNumbersInput,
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

    async def add_goal(self, goal: AddGoalInput) -> str:
        """Save the goal Grove will keep working on."""
        owner_id = await self._get_owner_id()
        try:
            schedule = await self._service.add_goal(
                owner_id,
                goal.title,
                goal.goal,
                goal.when,
                until=goal.until,
                conversation_id=current_conversation_id(),
            )
        except ScheduleTimeError as error:
            raise ToolError(f"{error}{TIME_HELP}") from error
        return self._confirm("Goal set:", schedule)

    async def add_trigger(self, trigger: AddTriggerInput) -> str:
        """Save the trigger; the worker starts watching within a minute."""
        if trigger.app not in self._watchable_apps:
            raise ToolError(APP_NOT_WATCHABLE.format(app=trigger.app))
        owner_id = await self._get_owner_id()
        repo = trigger.repo if trigger.app == "github" else None
        try:
            schedule = await self._service.add_trigger(
                owner_id,
                trigger.app,
                trigger.title,
                trigger.what,
                target=repo,
                starts=trigger.starts,
                until=trigger.until,
                conversation_id=current_conversation_id(),
            )
        except ScheduleTimeError as error:
            raise ToolError(str(error)) from error
        note = NO_CI_NOTE if trigger.app == "github" and repo is None else ""
        return f"{self._confirm('Trigger set:', schedule)}{note}"

    async def pause_schedule(self, change: PauseScheduleInput) -> str:
        """Pause or resume the schedules."""
        owner_id = await self._get_owner_id()
        verb = "Paused:" if change.paused else "Resumed:"
        changed: list[str] = []
        missing: list[str] = []
        for schedule_id in change.schedule_ids:
            schedule = await self._service.set_paused(owner_id, schedule_id, change.paused)
            if schedule is None:
                missing.append(f"#s{schedule_id}")
            else:
                changed.append(f"{verb} {format_schedule(schedule, self._service.clock)}")
        return report_changes(changed, missing, NOTHING_TO_PAUSE)

    async def move_schedule(self, move: MoveScheduleInput) -> str:
        """Give the schedules a new time."""
        owner_id = await self._get_owner_id()
        changed: list[str] = []
        missing: list[str] = []
        for schedule_id in move.schedule_ids:
            try:
                schedule = await self._service.move(owner_id, schedule_id, move.when)
            except TriggerTimeError as error:
                raise ToolError(str(error)) from error
            except ScheduleTimeError as error:
                raise ToolError(f"{error}{TIME_HELP}") from error
            if schedule is None:
                missing.append(f"#s{schedule_id}")
            else:
                changed.append(self._confirm("Moved:", schedule))
        return report_changes(changed, missing, NO_SCHEDULES)

    async def cancel_schedule(self, numbers: ScheduleNumbersInput) -> str:
        """Stop the schedules."""
        owner_id = await self._get_owner_id()
        changed: list[str] = []
        missing: list[str] = []
        for schedule_id in numbers.schedule_ids:
            schedule = await self._service.cancel(owner_id, schedule_id)
            if schedule is None:
                missing.append(f"#s{schedule_id}")
            else:
                changed.append(
                    f"Cancelled #s{schedule.id}: {schedule.title}. It will not fire again."
                )
        return report_changes(changed, missing, NO_SCHEDULES)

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
                owner_id,
                kind,
                title,
                when,
                repeat,
                instruction,
                todo_id,
                current_conversation_id(),
            )
        except ScheduleTimeError as error:
            raise ToolError(f"{error}{TIME_HELP}") from error

    def _confirm(self, verb: str, schedule: Schedule) -> str:
        """What the model is told after a change, with the exact worked-out time."""
        line = format_schedule(schedule, self._service.clock)
        return f"{verb} {line}. Tell the owner this exact time."


def build_schedule_tools(
    schedule_service: ScheduleService,
    get_owner_id: GetOwnerId,
    watchable_apps: Collection[str] = (),
) -> list[Tool]:
    """Create the reminder, scheduled-job, goal and trigger tools."""
    return ScheduleTools(schedule_service, get_owner_id, watchable_apps).tools()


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
