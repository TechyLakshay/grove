"""Postgres tables and the async connection to the database."""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MAX_NAME_LENGTH = 200
DATABASE_DOWN_HINT = "Is Postgres running? Start it with: docker compose up -d"
MAX_ENUM_LENGTH = 20
MAX_TASK_TITLE_LENGTH = 300
MAX_DUE_LENGTH = 100
MAX_INSTRUCTION_LENGTH = 1000
MAX_REPEAT_LENGTH = 50
MAX_TOOL_NAME_LENGTH = 100
MAX_RUN_ID_LENGTH = 100
MAX_ACTION_KEY_LENGTH = 200
MAX_CALL_KEY_LENGTH = 200
MAX_SOURCE_ID_LENGTH = 300
MAX_TOPIC_LENGTH = 100
MAX_APP_NAME_LENGTH = 50
MAX_TARGET_LENGTH = 2000
MAX_HOOK_TOKEN_LENGTH = 64
# Must match the embedding model in config/models.yaml (OpenAI text-embedding-3-small).
# pgvector's fast HNSW index supports at most 2000 dimensions.
EMBEDDING_DIMENSIONS = 1536

# Fixed names for keys and indexes, so Alembic migrations stay readable and repeatable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# The database fills these in, so every row gets a time even if the code forgets.
CreatedAt = Annotated[datetime, mapped_column(DateTime(timezone=True), server_default=func.now())]
UpdatedAt = Annotated[
    datetime,
    mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now()),
]


class DatabaseUnavailableError(Exception):
    """Grove cannot connect to Postgres."""


class Channel(StrEnum):
    """Where a conversation happens."""

    TELEGRAM = "telegram"
    API = "api"
    WEB = "web"


class MessageRole(StrEnum):
    """Who wrote a message."""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"


def enum_column(enum_class: type[StrEnum]) -> Enum:
    """A text column that stores an enum's values (e.g. "user"), not its names ("USER")."""
    return Enum(
        enum_class,
        native_enum=False,
        length=MAX_ENUM_LENGTH,
        values_callable=lambda members: [member.value for member in members],
    )


class Base(DeclarativeBase):
    """Parent of every table class."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    """A person who talks to Grove (for now, only the owner)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH))
    # Telegram IDs can be larger than a normal 32-bit integer.
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    created_at: Mapped[CreatedAt]


class Conversation(Base):
    """One chat thread between a user and Grove."""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    channel: Mapped[Channel] = mapped_column(enum_column(Channel))
    # The owner's "Auto" switch in the web chat: actions in this chat run without asking.
    auto_approve: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class MemoryKind(StrEnum):
    """What a memory is about."""

    # A lasting fact, e.g. "Owner's sister lives in Pune".
    FACT = "fact"
    # Something that happened at a point in time, e.g. "Owner had an interview on 3 Nov".
    EVENT = "event"


class Message(Base):
    """One message in a conversation."""

    __tablename__ = "messages"
    # Loading "the last N messages of a conversation" is the most common query.
    __table_args__ = (
        Index("ix_messages_conversation_id_created_at", "conversation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    role: Mapped[MessageRole] = mapped_column(enum_column(MessageRole))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[CreatedAt]


class Vote(StrEnum):
    """What the owner thought of one of Grove's replies."""

    UP = "up"
    DOWN = "down"


class Feedback(Base):
    """The owner's 👍 or 👎 on a reply; one per message, a new vote replaces the old one."""

    __tablename__ = "feedback"

    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    vote: Mapped[Vote] = mapped_column(enum_column(Vote))
    created_at: Mapped[CreatedAt]


class Memory(Base):
    """Something Grove learned about its owner, stored with an embedding for search."""

    __tablename__ = "memories"
    # HNSW makes "find the most similar memories" fast; cosine matches how embeddings are compared.
    __table_args__ = (
        Index(
            "ix_memories_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    kind: Mapped[MemoryKind] = mapped_column(enum_column(MemoryKind))
    # The message it was learned from; kept even if that message is later deleted.
    source_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    # Pinned by the owner: Grove sees it in every chat, not only when it fits the message.
    pinned: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[CreatedAt]


class TodoStatus(StrEnum):
    """Where a to-do stands."""

    OPEN = "open"
    DONE = "done"
    # Removed without being done ("clear my list"), so it is not counted as finished.
    DROPPED = "dropped"


class Todo(Base):
    """Something the owner needs to do themselves, tracked until it is done or dropped.

    A due date never sends anything by itself; a reminder is a separate Schedule.
    """

    __tablename__ = "todos"
    # The common question is "what is still open for this owner?".
    __table_args__ = (Index("ix_todos_user_id_status", "user_id", "status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(MAX_TASK_TITLE_LENGTH))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TodoStatus] = mapped_column(enum_column(TodoStatus), default=TodoStatus.OPEN)
    # Kept as the owner said it ("by Friday"); small models get date arithmetic wrong.
    due_text: Mapped[str | None] = mapped_column(String(MAX_DUE_LENGTH))
    # The same due date worked out in code; None when too vague ("next week").
    due_on: Mapped[date | None] = mapped_column(Date)
    # Only when a time was said ("Friday 5pm").
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScheduleKind(StrEnum):
    """What happens when a schedule fires."""

    # The owner gets "⏰ Reminder: ..." and does the thing themselves.
    REMINDER = "reminder"
    # Grove carries out an instruction with its tools and sends the result.
    ACTION = "action"
    # The morning brief: what is due today.
    BRIEF = "brief"
    # The evening wrap-up: what got done, what slips to tomorrow, one question.
    WRAPUP = "wrapup"
    # A standing goal Grove works on again and again; it speaks up only when there is news.
    GOAL = "goal"
    # "Tell me when X happens" in an app: no clock time, the worker watches for changes.
    TRIGGER = "trigger"


class ScheduleStatus(StrEnum):
    """Whether a schedule will still fire."""

    ACTIVE = "active"
    # On hold until the owner resumes it.
    PAUSED = "paused"
    # A one-time schedule that has fired, or a goal that was reached or has ended.
    FINISHED = "finished"
    CANCELLED = "cancelled"


class Schedule(Base):
    """Something that happens at a set time, once or repeating ("every day at 8")."""

    __tablename__ = "schedules"
    # The worker asks every minute: "which active schedules are due?".
    __table_args__ = (Index("ix_schedules_status_next_run_at", "status", "next_run_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[ScheduleKind] = mapped_column(enum_column(ScheduleKind))
    title: Mapped[str] = mapped_column(String(MAX_TASK_TITLE_LENGTH))
    # For actions: what Grove should do ("tell the owner a fresh joke").
    instruction: Mapped[str | None] = mapped_column(String(MAX_INSTRUCTION_LENGTH))
    # A reminder about a to-do; closing the to-do cancels the reminder.
    todo_id: Mapped[int | None] = mapped_column(ForeignKey("todos.id", ondelete="SET NULL"))
    # The chat it was set up in; its results are delivered back there (None: no chat, or the
    # chat was deleted, so they go to the latest Telegram conversation).
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL")
    )
    # As the owner said it ("every day at 8am"), so a wrongly worked-out time is easy to spot.
    when_text: Mapped[str] = mapped_column(String(MAX_DUE_LENGTH))
    # None = once; otherwise a rule worked out in code, e.g. "daily" or "weekly:mon,thu".
    repeat: Mapped[str | None] = mapped_column(String(MAX_REPEAT_LENGTH))
    # For goals: what Grove found so far, so the next run can tell what is new.
    notes: Mapped[str | None] = mapped_column(Text)
    # For goals: no runs after this moment (None: until reached or cancelled).
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # For triggers: the app to watch ("gmail"), and which part of it ("owner/repo" on GitHub).
    app: Mapped[str | None] = mapped_column(String(MAX_APP_NAME_LENGTH))
    target: Mapped[str | None] = mapped_column(String(MAX_TARGET_LENGTH))
    # For triggers on any other connected app: what to pass to the read tool in `target`.
    arguments: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    # For triggers: what Grove does when it fires; None = only tell the owner.
    then_do: Mapped[str | None] = mapped_column(String(MAX_INSTRUCTION_LENGTH))
    # For triggers: the one exact call the owner approved in advance ({"tool", "arguments"}). It
    # runs as it is, without asking and without the model; None = every write action asks.
    approved_action: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    # For webhook triggers: the secret part of its address. Whoever has it can send events.
    hook_token: Mapped[str | None] = mapped_column(String(MAX_HOOK_TOKEN_LENGTH), unique=True)
    # For triggers: up to when the app was checked, and what was there (item -> short text), so
    # the next look can tell what changed. Saved, so a restart misses and repeats nothing.
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seen: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    # When it fires next (triggers: from when they watch); None once a one-time one has fired.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[ScheduleStatus] = mapped_column(
        enum_column(ScheduleStatus), default=ScheduleStatus.ACTIVE
    )
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class RunStatus(StrEnum):
    """How one firing of a schedule went."""

    RUNNING = "running"
    SENT = "sent"
    # A goal was worked on, but there was no news, so nothing was sent.
    QUIET = "quiet"
    FAILED = "failed"
    # Too late to be useful (e.g. the worker was off), so nothing was sent.
    SKIPPED = "skipped"


class ScheduleRun(Base):
    """One firing of a schedule: a log, and the guarantee that each occurrence runs once."""

    __tablename__ = "schedule_runs"
    # Two workers, or a retry after a crash, can never run the same occurrence twice.
    __table_args__ = (
        UniqueConstraint("schedule_id", "due_at", name="uq_schedule_runs_schedule_id_due_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    schedule_id: Mapped[int] = mapped_column(
        ForeignKey("schedules.id", ondelete="CASCADE"), index=True
    )
    # Which occurrence this was.
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[RunStatus] = mapped_column(enum_column(RunStatus))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    """Something Grove told the owner unasked, for the bell in the web app."""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_id_id", "user_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The chat it was also written to; None if that chat was deleted since.
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL")
    )
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
    # None until the owner has opened the bell.
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HookEvent(Base):
    """Something another program sent to a webhook trigger, until the worker has handled it."""

    __tablename__ = "hook_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    schedule_id: Mapped[int] = mapped_column(
        ForeignKey("schedules.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[CreatedAt]


class Nudge(Base):
    """Something Grove told the owner unasked (see grove/workers/checkin.py)."""

    __tablename__ = "nudges"
    # Every check asks: "what did I already bring up today?".
    __table_args__ = (Index("ix_nudges_user_id_created_at", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The trigger that told it; None for a check-in, and only those count for the daily limit.
    schedule_id: Mapped[int | None] = mapped_column(ForeignKey("schedules.id", ondelete="CASCADE"))
    # The email, calendar event or to-do it was about, so it is not brought up twice a day.
    source_id: Mapped[str] = mapped_column(String(MAX_SOURCE_ID_LENGTH))
    message: Mapped[str] = mapped_column(Text)
    # The chat message it became, for the "quiet this topic" button under it.
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    # In a few words, e.g. "emails from recruiters"; `quiet` means: never bring this up again.
    topic: Mapped[str | None] = mapped_column(String(MAX_TOPIC_LENGTH))
    quiet: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[CreatedAt]


class ToolAccess(StrEnum):
    """Whether a tool only looks at things or changes something in the world."""

    READ = "read"
    # Changes only Grove's own data (e.g. its task list), never the outside world, so it runs
    # without asking.
    INTERNAL = "internal"
    # Write tools (send, delete, buy) always need the owner's approval first.
    WRITE = "write"


class ToolCallStatus(StrEnum):
    """How a tool call ended."""

    OK = "ok"
    ERROR = "error"
    # The owner said no, so the tool never ran.
    REJECTED = "rejected"


class ApprovalStatus(StrEnum):
    """Where a request to run a write tool stands."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    # Not answered in time; old requests are not run, because the situation may have changed.
    EXPIRED = "expired"


class Approval(Base):
    """A write action the agent wants to take, waiting for (or decided by) the owner."""

    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # The paused agent run, so the right run is resumed.
    run_id: Mapped[str] = mapped_column(String(MAX_RUN_ID_LENGTH), index=True)
    # Which action this is: LangGraph's pause ID plus the tool call's ID. The pause ID alone
    # is not enough, because every pause within one step shares it.
    action_key: Mapped[str] = mapped_column(String(MAX_ACTION_KEY_LENGTH), unique=True)
    # Where the rest of the reply goes once the owner decides.
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    tool_name: Mapped[str] = mapped_column(String(MAX_TOOL_NAME_LENGTH))
    arguments: Mapped[dict[str, object]] = mapped_column(JSONB)
    # What the owner is shown, e.g. "Save a note: buy milk".
    summary: Mapped[str] = mapped_column(Text)
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_column(ApprovalStatus), default=ApprovalStatus.PENDING
    )
    created_at: Mapped[CreatedAt]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLogEntry(Base):
    """One tool call: what was asked, what came back, and how long it took. Never edited."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # The agent run (LangGraph thread ID) that made the call, to see all steps of one run.
    run_id: Mapped[str] = mapped_column(String(MAX_RUN_ID_LENGTH), index=True)
    tool_name: Mapped[str] = mapped_column(String(MAX_TOOL_NAME_LENGTH))
    access: Mapped[ToolAccess] = mapped_column(enum_column(ToolAccess))
    arguments: Mapped[dict[str, object]] = mapped_column(JSONB)
    output: Mapped[str] = mapped_column(Text)
    status: Mapped[ToolCallStatus] = mapped_column(enum_column(ToolCallStatus))
    duration_ms: Mapped[int] = mapped_column(Integer)
    # The run ID plus the model's ID for this tool call. A run that is retried or resumed asks
    # for the same call again; this key shows it already ran, so it is not done twice.
    call_key: Mapped[str | None] = mapped_column(String(MAX_CALL_KEY_LENGTH), index=True)
    created_at: Mapped[CreatedAt]


def create_database_engine(database_url: str) -> AsyncEngine:
    """Create the connection pool. Nothing connects until the first query."""
    # pre_ping replaces connections that died, e.g. after Postgres restarts.
    return create_async_engine(database_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create the factory that opens database sessions."""
    # Keep loaded objects usable after commit instead of reloading them on next access.
    return async_sessionmaker(engine, expire_on_commit=False)


async def check_database_connection(engine: AsyncEngine) -> None:
    """Fail at startup with a clear message if Postgres cannot be reached."""
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except (OSError, OperationalError) as error:
        raise DatabaseUnavailableError(
            f"Cannot connect to Postgres. {DATABASE_DOWN_HINT} Details: {error}"
        ) from error
