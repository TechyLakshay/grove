"""Reminder tools: save a task with a due time; Grove's worker acts on it at that time.

- set_reminder: the owner gets "⏰ Reminder: ..." (they do the thing).
- schedule_action: Grove does the thing itself ("send me a joke at 5:19") and sends the result.

They only change Grove's own task list, so they run without an approval prompt. The time is
worked out in code (see resolve_due), and the exact time is returned, so the model can tell
the owner what it understood ("Reminder set for Fri 13 Nov, 06:00 PM").
"""

from collections.abc import Awaitable, Callable

from pydantic import BaseModel, Field

from grove.core.database import (
    MAX_DUE_LENGTH,
    MAX_INSTRUCTION_LENGTH,
    MAX_TASK_TITLE_LENGTH,
    ToolAccess,
)
from grove.memory.tasks import TaskService, format_spoken_time, resolve_due
from grove.tools.registry import Tool, ToolError

SET_REMINDER_DESCRIPTION = (
    "Set a reminder: Grove messages the owner on Telegram at that time. Use it whenever they "
    "ask to be reminded, and tell them the exact time it was set for. The time can be words "
    "like 'today 6 pm', 'in 30 minutes', 'tomorrow 7am', or 'kal subah 7 baje'."
)
SET_REPLY = "Reminder set: {what}, at {when}. The owner gets a Telegram message then."
SCHEDULE_ACTION_DESCRIPTION = (
    "Schedule something for Grove to DO later, e.g. 'send me a joke at 5:19', 'tomorrow 7am "
    "tell me the weather in Mohali', 'tonight 10pm summarise today's AI news'. At that time "
    "Grove carries out the instruction (with its tools) and sends the owner the result on "
    "Telegram. Use set_reminder instead when the owner only wants to be reminded to do "
    "something themselves."
)
SCHEDULED_REPLY = (
    "Scheduled for {when}: Grove will {instruction}. The owner gets the result on Telegram then."
)
UNCLEAR_TIME = (
    "could not work out a future time from {when!r}. Ask the owner for a clear time, "
    "like 'today 6 pm' or 'in 30 minutes'."
)


class SetReminderInput(BaseModel):
    """What the model passes to set_reminder."""

    what: str = Field(
        min_length=1, max_length=MAX_TASK_TITLE_LENGTH, description="What to remind about."
    )
    when: str = Field(
        min_length=1, max_length=MAX_DUE_LENGTH, description="When, in the owner's words."
    )


class ScheduleActionInput(BaseModel):
    """What the model passes to schedule_action."""

    instruction: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTION_LENGTH,
        description=(
            "What Grove should do at that time, written as an instruction to Grove, "
            "e.g. 'tell the owner a fresh joke'."
        ),
    )
    when: str = Field(
        min_length=1, max_length=MAX_DUE_LENGTH, description="When, in the owner's words."
    )


def short_title(instruction: str) -> str:
    """A task title from the instruction, cut to fit the title column."""
    if len(instruction) <= MAX_TASK_TITLE_LENGTH:
        return instruction
    return instruction[: MAX_TASK_TITLE_LENGTH - 1] + "…"


def build_reminder_tools(
    task_service: TaskService, get_owner_id: Callable[[], Awaitable[int]]
) -> list[Tool]:
    """Create the reminder tool, saving reminders as the owner's tasks."""

    async def set_reminder(reminder: SetReminderInput) -> str:
        """Save the reminder as a task with a due time, or explain why the time is unclear."""
        clock = task_service.clock
        if resolve_due(reminder.when, clock.now()) is None:
            raise ToolError(UNCLEAR_TIME.format(when=reminder.when))
        task = await task_service.add_task(await get_owner_id(), reminder.what, reminder.when)
        return SET_REPLY.format(what=task.title, when=format_spoken_time(task.due_at, clock))

    async def schedule_action(action: ScheduleActionInput) -> str:
        """Save the action as a task Grove runs when due, or explain why the time is unclear."""
        clock = task_service.clock
        if resolve_due(action.when, clock.now()) is None:
            raise ToolError(UNCLEAR_TIME.format(when=action.when))
        task = await task_service.add_task(
            await get_owner_id(),
            short_title(action.instruction),
            action.when,
            instruction=action.instruction,
        )
        return SCHEDULED_REPLY.format(
            when=format_spoken_time(task.due_at, clock), instruction=action.instruction
        )

    return [
        Tool(
            name="set_reminder",
            description=SET_REMINDER_DESCRIPTION,
            input_model=SetReminderInput,
            access=ToolAccess.INTERNAL,
            run=set_reminder,
        ),
        # Internal: it only saves a task. Anything the action later does that changes the
        # world (save a note, use a shop) still asks for approval when it runs.
        Tool(
            name="schedule_action",
            description=SCHEDULE_ACTION_DESCRIPTION,
            input_model=ScheduleActionInput,
            access=ToolAccess.INTERNAL,
            run=schedule_action,
        ),
    ]
