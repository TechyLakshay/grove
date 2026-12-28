"""What the web app's API sends back, and the functions that build it from Grove's records.

Each answer is one Pydantic model listing exactly the fields that may leave the server.

Nothing here reads settings, tokens, keys, tool arguments or tool output, so no secret and no
email or page text can reach the browser through these answers by accident.
"""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from grove.core.config import Clock
from grove.core.database import (
    Approval,
    AuditLogEntry,
    Conversation,
    Memory,
    Message,
    MessageRole,
    Notification,
    Schedule,
    ScheduleKind,
    ScheduleRun,
    Todo,
    TodoStatus,
    Vote,
)
from grove.memory.dates import format_spoken_day, format_spoken_time
from grove.memory.preferences import write_atomically
from grove.memory.schedules import SCHEDULED_ACTION_PREFIX
from grove.tools.registry import always_asks

APPEARANCE_FILE_NAME = "appearance.json"
MAX_TITLE_LENGTH = 60
NEW_CHAT_TITLE = "New chat"
SCHEDULED_TITLE = "Scheduled: "
# How the web app is told a message was a scheduled action Grove ran, not something typed.
SCHEDULED_ROLE = "scheduled"
# Tool name starts → the app the owner knows. Checked in order; the first match wins.
APP_NAMES = (
    ("google_gmail_", "Gmail"),
    ("google_calendar_", "Google Calendar"),
    ("google_docs_", "Google Docs"),
    ("slack_", "Slack"),
    ("calculator_", "Calculator"),
    ("browser_", "Browser"),
    ("web_", "Web search"),
    ("browse_", "Web search"),
)
TODO_TOOLS = {"add_todo", "complete_todo", "drop_todo", "move_todo"}
SCHEDULE_TOOLS = {
    "set_reminder",
    "schedule_action",
    "add_goal",
    "pause_schedule",
    "move_schedule",
    "cancel_schedule",
}
MascotKind = Literal[
    "sprout", "acorn", "mushroom", "firefly", "cactus", "pebble", "fox", "owl", "frog", "bunny"
]


class Appearance(BaseModel):
    """How the owner's assistant looks in the web app: its name, character and colour."""

    name: str = Field(default="Grove", min_length=1, max_length=20)
    kind: MascotKind = "sprout"
    color: str = Field(default="#4CCB98", pattern=r"^#[0-9A-Fa-f]{6}$")


class AppearanceFile:
    """Keeps the owner's Appearance in grove_data/appearance.json."""

    def __init__(self, data_folder: Path) -> None:
        """Use appearance.json in the owner's data folder."""
        self.path = data_folder / APPEARANCE_FILE_NAME
        self._write_lock = asyncio.Lock()

    async def load(self) -> Appearance:
        """The saved look, or the default one if none is saved or the file is broken."""
        if not self.path.exists():
            return Appearance()
        text = await asyncio.to_thread(self.path.read_text, encoding="utf-8")
        try:
            return Appearance.model_validate_json(text)
        except ValidationError:
            return Appearance()

    async def save(self, appearance: Appearance) -> Appearance:
        """Save a new look (written to a temporary file first, then swapped in)."""
        async with self._write_lock:
            await asyncio.to_thread(write_atomically, self.path, appearance.model_dump_json())
        return appearance


class SessionView(BaseModel):
    """Whether the browser is signed in, and whether a password exists yet."""

    authenticated: bool
    password_set: bool


class ConversationView(BaseModel):
    """One conversation in the sidebar."""

    id: int
    channel: str
    title: str
    # The chat's Ask / Auto switch: true = actions run without asking.
    auto_approve: bool
    updated_at: datetime


class MessageView(BaseModel):
    """One chat message (owner or Grove)."""

    id: int
    role: str
    content: str
    created_at: datetime
    # The owner's 👍 or 👎 on it, if any.
    vote: Vote | None = None
    # For a check-in: whether the owner silenced its topic. None for every other message.
    quiet: bool | None = None


class ApprovalView(BaseModel):
    """An action waiting for (or decided by) the owner, as on the Telegram card."""

    id: int
    conversation_id: int
    app: str
    tool_name: str
    summary: str
    status: str
    created_at: datetime
    decided_at: datetime | None
    # False when "Always allow" would change nothing, so it is not offered.
    can_always_allow: bool


class TodoView(BaseModel):
    """One to-do."""

    id: int
    title: str
    notes: str | None
    status: str
    due_label: str | None
    due_on: str | None
    overdue: bool
    created_at: datetime
    closed_at: datetime | None


class LastRunView(BaseModel):
    """How a schedule's last run went."""

    status: str
    finished_at: datetime | None


class NotificationView(BaseModel):
    """Something Grove told the owner unasked."""

    id: int
    text: str
    # The chat to open; None if it was deleted.
    conversation_id: int | None
    created_at: datetime
    is_read: bool


class BellView(BaseModel):
    """What is behind the bell."""

    unread: int
    items: list[NotificationView]
    # False when nothing watches triggers or sends reminders right now.
    worker_running: bool


class ReadNotificationsRequest(BaseModel):
    """The newest notification the owner has seen."""

    up_to_id: int = Field(ge=1)


class ScheduleView(BaseModel):
    """One reminder, scheduled action or Grove job."""

    id: int
    kind: str
    title: str
    when_text: str
    repeat: str | None
    next_run_at: datetime | None
    status: str
    last_run: LastRunView | None
    # Has an address other programs can send events to (see WebhookAddressView).
    is_webhook: bool


class WebhookAddressView(BaseModel):
    """Where to send a webhook trigger's events; the page adds its own https://... before it."""

    path: str


class ActivityView(BaseModel):
    """One audit log entry, without its arguments or output (those can hold email text)."""

    id: int
    created_at: datetime
    app: str
    action: str
    access: str
    status: str
    duration_ms: int


class SkillView(BaseModel):
    """One recipe in the skill library."""

    id: str
    name: str
    when: str
    steps: list[str]


class MemoryView(BaseModel):
    """One thing Grove remembers."""

    id: int
    content: str
    kind: str
    created_at: datetime
    pinned: bool
    # The chat it was learned in; None if that chat was deleted since.
    conversation_id: int | None


class PreferenceView(BaseModel):
    """One preference Grove learned."""

    key: str
    value: str


class ProfileView(BaseModel):
    """The owner's "About me" text and learned preferences."""

    about: str
    preferences: list[PreferenceView]


class ToolView(BaseModel):
    """One tool of a connector, and whether it only reads."""

    name: str
    read_only: bool


class AllowedToolView(BaseModel):
    """A tool the owner set to "Always allow": it runs without an approval card."""

    name: str
    app: str
    action: str


def allowed_tool_view(tool_name: str) -> AllowedToolView:
    """Show an always-allowed tool by its app and action, e.g. Gmail · send."""
    return AllowedToolView(
        name=tool_name, app=app_for_tool(tool_name), action=readable_action(tool_name)
    )


class ConnectorView(BaseModel):
    """One connector: its status and tools (never its config, command or keys)."""

    name: str
    description: str
    state: Literal["connected", "failed", "disabled"]
    tools: list[ToolView]


class HealthView(BaseModel):
    """The state of Grove's parts."""

    status: Literal["ok", "unhealthy"]
    database: str
    redis: str
    worker: str


class TodayView(BaseModel):
    """Everything the Home page shows, in one answer."""

    now: datetime
    appearance: Appearance
    todos_due: list[TodoView]
    open_todo_count: int
    pending_approvals: list[ApprovalView]
    upcoming: list[ScheduleView]


def app_for_tool(tool_name: str) -> str:
    """The app a tool belongs to, as the owner calls it: "Gmail", "To-dos", "Grove"."""
    for prefix, app in APP_NAMES:
        if tool_name.startswith(prefix):
            return app
    if tool_name in TODO_TOOLS:
        return "To-dos"
    if tool_name in SCHEDULE_TOOLS:
        return "Schedules"
    return "Grove"


def readable_action(tool_name: str) -> str:
    """A tool name without its app part, in words: google_gmail_send → "send"."""
    for prefix, _app in APP_NAMES:
        if tool_name.startswith(prefix):
            return tool_name.removeprefix(prefix).replace("_", " ") or tool_name
    return tool_name.replace("_", " ")


def scheduled_instruction(text: str) -> str | None:
    """The instruction of a due scheduled action, or None for an ordinary message."""
    if not text.startswith(SCHEDULED_ACTION_PREFIX):
        return None
    return text.removeprefix(SCHEDULED_ACTION_PREFIX).strip()


def conversation_view(conversation: Conversation, first_message: str | None) -> ConversationView:
    """A conversation, titled with the start of the owner's first message."""
    first = first_message or ""
    instruction = scheduled_instruction(first)
    if instruction is not None:
        first = f"{SCHEDULED_TITLE}{instruction}"
    title = " ".join(first.split()) or NEW_CHAT_TITLE
    if len(title) > MAX_TITLE_LENGTH:
        title = f"{title[: MAX_TITLE_LENGTH - 1]}…"
    return ConversationView(
        id=conversation.id,
        channel=str(conversation.channel),
        title=title,
        auto_approve=conversation.auto_approve,
        updated_at=conversation.updated_at,
    )


def message_view(
    message: Message, vote: Vote | None = None, quiet: bool | None = None
) -> MessageView:
    """A chat message; a due scheduled action shows as role "scheduled" with its instruction."""
    instruction = (
        scheduled_instruction(message.content) if message.role == MessageRole.USER else None
    )
    return MessageView(
        id=message.id,
        role=SCHEDULED_ROLE if instruction is not None else str(message.role),
        content=instruction if instruction is not None else message.content,
        vote=vote,
        quiet=quiet,
        created_at=message.created_at,
    )


def approval_view(approval: Approval) -> ApprovalView:
    """An approval request, without its raw tool arguments."""
    return ApprovalView(
        id=approval.id,
        conversation_id=approval.conversation_id,
        app=app_for_tool(approval.tool_name),
        tool_name=approval.tool_name,
        summary=approval.summary,
        status=str(approval.status),
        created_at=approval.created_at,
        decided_at=approval.decided_at,
        can_always_allow=not always_asks(approval.run_id, approval.tool_name),
    )


def todo_view(todo: Todo, clock: Clock) -> TodoView:
    """A to-do with a short due label ("Fri 18 Dec", "5 PM") and whether it is late."""
    now = clock.now()
    is_open = todo.status == TodoStatus.OPEN
    if todo.due_at is not None:
        due_label: str | None = format_spoken_time(clock.local(todo.due_at))
        overdue = is_open and todo.due_at < now
    elif todo.due_on is not None:
        due_label = format_spoken_day(todo.due_on)
        overdue = is_open and todo.due_on < now.date()
    else:
        due_label, overdue = todo.due_text, False
    return TodoView(
        id=todo.id,
        title=todo.title,
        notes=todo.notes,
        status=str(todo.status),
        due_label=due_label,
        due_on=todo.due_on.isoformat() if todo.due_on else None,
        overdue=overdue,
        created_at=todo.created_at,
        closed_at=todo.closed_at,
    )


def schedule_view(schedule: Schedule, last_run: ScheduleRun | None) -> ScheduleView:
    """A schedule and how its last run went (its instruction text stays on the server)."""
    return ScheduleView(
        id=schedule.id,
        kind=str(schedule.kind),
        title=schedule.title,
        when_text=schedule.when_text,
        repeat=schedule.repeat,
        # A trigger has no next time: it fires when something happens.
        next_run_at=None if schedule.kind == ScheduleKind.TRIGGER else schedule.next_run_at,
        status=str(schedule.status),
        last_run=(
            LastRunView(status=str(last_run.status), finished_at=last_run.finished_at)
            if last_run is not None
            else None
        ),
        is_webhook=schedule.hook_token is not None,
    )


def notification_view(notification: Notification) -> NotificationView:
    """A notification for the bell."""
    return NotificationView(
        id=notification.id,
        text=notification.text,
        conversation_id=notification.conversation_id,
        created_at=notification.created_at,
        is_read=notification.read_at is not None,
    )


def activity_view(entry: AuditLogEntry) -> ActivityView:
    """An audit log entry, summarised: which app, what kind of action, how it ended."""
    return ActivityView(
        id=entry.id,
        created_at=entry.created_at,
        app=app_for_tool(entry.tool_name),
        action=readable_action(entry.tool_name),
        access=str(entry.access),
        status=str(entry.status),
        duration_ms=entry.duration_ms,
    )


def memory_view(memory: Memory, conversation_id: int | None = None) -> MemoryView:
    """A memory, without its embedding."""
    return MemoryView(
        id=memory.id,
        content=memory.content,
        kind=str(memory.kind),
        created_at=memory.created_at,
        pinned=memory.pinned,
        conversation_id=conversation_id,
    )
