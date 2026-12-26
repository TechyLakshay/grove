"""Planner tools: the owner's to-dos, reminders, and jobs Grove does at set times.

- add_todo / move_todo / complete_todo / drop_todo: things the owner does themselves.
- set_reminder: the owner gets "⏰ Reminder: ..." at a time, once or repeating.
- schedule_action: Grove does something itself at a time ("send me a joke at 5:19").
- add_goal: Grove keeps working on something and speaks up when there is news.
- add_trigger: when something happens (app, web page, file, webhook), tell the owner or do it.
- let_trigger_act_alone: approve one exact action a trigger then does without asking.
- pause_schedule: put a repeating one or a trigger on hold, or resume it.
- move_schedule / cancel_schedule: change or stop reminders, jobs, or the morning brief.

All but let_trigger_act_alone only change Grove's own lists, so they run without an approval
prompt. Each one returns
exactly what happened (number, worked-out time), so the reply never has to guess.
Tools that change existing items take several numbers at once: every tool call is another
slow model round trip, so "move 16, 17 and 18 to today" should be one call, not three.
"""

import re
from collections.abc import Awaitable, Callable, Collection
from typing import Literal
from urllib.parse import urlsplit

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
from grove.tools.registry import PREAPPROVE_TOOL, Tool, ToolError, tool_context_if_any
from grove.tools.watching import AppReadError, Look, source_name

GetOwnerId = Callable[[], Awaitable[int]]
CloseTodo = Callable[[int, int], Awaitable[Todo | None]]
# Looks once at (app, target, arguments); raises AppReadError if that can't be watched.
FirstLook = Callable[[str, str | None, dict[str, object] | None], Awaitable[Look]]
# The registered tool with this name, if there is one.
FindTool = Callable[[str], Tool | None]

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
    "they didn't say when, ask first. Only for asking how something of theirs went, you pick it."
)
ADD_GOAL_DESCRIPTION = (
    "Keep working on something for the owner until it is reached: 'track my job applications', "
    "'tell me when the price is under 60k'. Grove works on it at each run, remembers what it "
    "found, and messages only when there is news. For the same message every time (weather, a "
    "joke), use schedule_action. If they didn't say how often, ask or suggest once a day."
)
ADD_TRIGGER_DESCRIPTION = (
    "When something happens, tell the owner, and do something if they asked: 'when an urgent "
    "email comes', 'when CI fails', 'when this page changes', 'any news about X', 'when HR "
    "replies, draft an answer'. Grove watches all the time, so never ask for a time or how often."
)
MAX_ALONE_PER_DAY = 3
LET_TRIGGER_ACT_DESCRIPTION = (
    "Let a trigger do one fixed action by itself when it fires, without asking then, e.g. send "
    "this exact email to this person. The owner approves it once, now. Set the trigger with "
    "add_trigger first."
)
ALONE_SUMMARY = (
    "Let trigger #s{trigger_id} do exactly this by itself, without asking again, each time it "
    "fires (at most {limit} times a day):\n{tool}\n{details}"
)
ALONE_CONFIRMED = (
    "Approved: {line}. When it fires, exactly this runs without asking, at most {limit} times a "
    "day; after that the owner is only told."
)
NOT_AN_APP_ACTION = (
    "{tool!r} is not an action of a connected app. Find its exact name with find_tools."
)
WRONG_ARGUMENTS = "{tool} needs {required}, and takes only {known}."
NO_SUCH_TRIGGER = "There is no active trigger #s{trigger_id}. Set it with add_trigger first."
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
TARGET_MISSING = {
    "web_page": "target must be the page's link. Ask the owner for it, or find it first.",
    "web_search": "target must be the words to search for.",
    "other": "target must be the name of that app's read tool. Find it with find_tools first.",
}
# Without a login these only show a sign-in page, which never changes.
PRIVATE_SITES = (
    "notion.so",
    "notion.com",
    "docs.google.com",
    "drive.google.com",
    "mail.google.com",
    "calendar.google.com",
)
PRIVATE_PAGE = (
    "{host} needs the owner's login, so its pages can't be watched as a web_page. Use app gmail or "
    "calendar for those, else app 'other' with that app's read tool (find_tools). If the app "
    "isn't connected, say so; don't set another trigger instead."
)
BAD_REPO = "target must be 'owner/name' for GitHub."
REPO_PATTERN = re.compile(r"[\w.-]+/[\w.-]+")
CANNOT_WATCH = "this can't be watched, so no trigger was set: {error}"
WEBHOOK_NOTE = (
    " Its secret address is on the Schedules page of Grove's web app (Copy address); you can't "
    "see it, so tell the owner to copy it there."
)
INBOX_NOTE = " It watches the folder grove_data/inbox on the computer Grove runs on."
# Looked at once before the trigger is saved.
TRIED_FIRST = {"web_page", "web_search", "other", "files"}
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

    app: Literal[
        "gmail", "calendar", "github", "web_page", "web_search", "files", "webhook", "other"
    ] = Field(
        description="web_search: news on a topic. files: a file lands in Grove's inbox folder. "
        "webhook: another program or phone shortcut calls Grove. other: any other connected app, "
        "e.g. Notion."
    )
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
    target: str | None = Field(
        default=None,
        max_length=MAX_TARGET_LENGTH,
        description="github: 'owner/name', needed for CI runs. web_page: its link. web_search: "
        "the search words. other: the exact name of the app's read tool that shows it.",
    )
    arguments: dict[str, object] | None = Field(
        default=None, description="Only for other: what to pass to that read tool."
    )
    then_do: str | None = Field(
        default=None,
        max_length=MAX_INSTRUCTION_LENGTH,
        description="The work to do then: 'summarise the file', 'draft a polite reply'. Leave it "
        "out only if they just want to be told that it happened.",
    )


class LetTriggerActInput(BaseModel):
    """What the model passes to let_trigger_act_alone."""

    trigger_id: int = Field(ge=1, description="The trigger's number: 25 for #s25.")
    tool: str = Field(description="Exact name of the app's tool to run, e.g. google_gmail_send.")
    arguments: dict[str, object] = Field(
        description="Everything that tool needs, final and complete, e.g. to, subject and body. "
        "It runs exactly like this every time, with no placeholders."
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


def check_target(trigger: AddTriggerInput) -> str | None:
    """What exactly to watch, or a ToolError that says what is missing."""
    target = (trigger.target or "").strip() or None
    if target is None and trigger.app in TARGET_MISSING:
        raise ToolError(TARGET_MISSING[trigger.app])
    if trigger.app == "github" and target and not REPO_PATTERN.fullmatch(target):
        raise ToolError(BAD_REPO)
    if trigger.app == "web_page" and target:
        return check_page(target if "://" in target else f"https://{target}")
    return target if trigger.app in TARGET_MISSING or trigger.app == "github" else None


def check_page(url: str) -> str:
    """The page's address, unless it can only be read after signing in."""
    host = urlsplit(url).hostname or ""
    if any(host == site or host.endswith(f".{site}") for site in PRIVATE_SITES):
        raise ToolError(PRIVATE_PAGE.format(host=host))
    return url


def alone_summary(request: LetTriggerActInput) -> str:
    """The card the owner approves. Nothing is shortened: what they read is what will run."""
    details = "\n".join(f"{name}: {value}" for name, value in request.arguments.items())
    return ALONE_SUMMARY.format(
        trigger_id=request.trigger_id, limit=MAX_ALONE_PER_DAY, tool=request.tool, details=details
    )


def check_app_action(tool: Tool | None, request: LetTriggerActInput) -> None:
    """Refuse an action that can't work, now rather than when the trigger fires."""
    if tool is None or tool.connector is None or tool.access != ToolAccess.WRITE:
        raise ToolError(NOT_AN_APP_ACTION.format(tool=request.tool))
    schema = tool.parameters()
    required, known = set(schema.get("required", [])), set(schema.get("properties", {}))
    given = set(request.arguments)
    if not required <= given or not given <= known:
        raise ToolError(
            WRONG_ARGUMENTS.format(
                tool=request.tool, required=sorted(required), known=sorted(known)
            )
        )


def trigger_note(app: str, target: str | None) -> str:
    """What else the owner should know about a new trigger."""
    if app == "github" and target is None:
        return NO_CI_NOTE
    return {"webhook": WEBHOOK_NOTE, "files": INBOX_NOTE}.get(app, "")


class ScheduleTools:
    """The reminder and scheduled-job tools, sharing one schedule service."""

    def __init__(
        self,
        schedule_service: ScheduleService,
        get_owner_id: GetOwnerId,
        watchable_apps: Collection[str],
        first_look: FirstLook | None,
        find_tool: FindTool,
    ) -> None:
        """Save schedules with the given service, for the owner; try triggers out first."""
        self._find_tool = find_tool
        self._service = schedule_service
        self._get_owner_id = get_owner_id
        self._watchable_apps = watchable_apps
        self._first_look = first_look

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
            Tool(
                name=PREAPPROVE_TOOL,
                description=LET_TRIGGER_ACT_DESCRIPTION,
                input_model=LetTriggerActInput,
                # Unlike the others it leads to real actions, so the owner must approve it.
                access=ToolAccess.WRITE,
                run=self.let_trigger_act_alone,
                approval_summary=alone_summary,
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
        target = check_target(trigger)
        arguments = trigger.arguments if trigger.app == "other" else None
        already_there = await self._try_out(trigger.app, target, arguments)
        owner_id = await self._get_owner_id()
        try:
            schedule = await self._service.add_trigger(
                owner_id,
                trigger.app,
                trigger.title,
                trigger.what,
                target=target,
                starts=trigger.starts,
                until=trigger.until,
                conversation_id=current_conversation_id(),
                where=source_name(trigger.app, target),
                arguments=arguments,
                then_do=trigger.then_do,
                seen=already_there,
            )
        except ScheduleTimeError as error:
            raise ToolError(str(error)) from error
        return f"{self._confirm('Trigger set:', schedule)}{trigger_note(trigger.app, target)}"

    async def let_trigger_act_alone(self, request: LetTriggerActInput) -> str:
        """Save the exact action the owner just approved for a trigger."""
        check_app_action(self._find_tool(request.tool), request)
        trigger = await self._service.approve_action(
            await self._get_owner_id(), request.trigger_id, request.tool, request.arguments
        )
        if trigger is None:
            raise ToolError(NO_SUCH_TRIGGER.format(trigger_id=request.trigger_id))
        line = format_schedule(trigger, self._service.clock)
        return ALONE_CONFIRMED.format(line=line, limit=MAX_ALONE_PER_DAY)

    async def _try_out(
        self, app: str, target: str | None, arguments: dict[str, object] | None
    ) -> dict[str, str] | None:
        """Look once, so the owner hears now if it can't be watched; files already there."""
        if self._first_look is None or app not in TRIED_FIRST:
            return None
        try:
            look = await self._first_look(app, target, arguments)
        except AppReadError as error:
            raise ToolError(CANNOT_WATCH.format(error=error)) from error
        # For pages and apps the first real look also checks "is it already true?".
        return look.seen if app in {"files", "web_search"} else None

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
    first_look: FirstLook | None = None,
    find_tool: FindTool = lambda _: None,
) -> list[Tool]:
    """Create the reminder, scheduled-job, goal and trigger tools."""
    schedule_tools = ScheduleTools(
        schedule_service, get_owner_id, watchable_apps, first_look, find_tool
    )
    return schedule_tools.tools()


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
