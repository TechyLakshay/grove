"""Postgres tables and the async connection to the database."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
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
MAX_TOOL_NAME_LENGTH = 100
MAX_RUN_ID_LENGTH = 100
MAX_ACTION_KEY_LENGTH = 200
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
    created_at: Mapped[CreatedAt]


class TaskStatus(StrEnum):
    """Where a task stands. Phase 4 adds statuses for tasks Grove works on itself."""

    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


class Task(Base):
    """Something the owner needs to do, tracked until it is done."""

    __tablename__ = "tasks"
    # The common question is "what is still open for this owner?".
    __table_args__ = (Index("ix_tasks_user_id_status", "user_id", "status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(MAX_TASK_TITLE_LENGTH))
    status: Mapped[TaskStatus] = mapped_column(enum_column(TaskStatus), default=TaskStatus.OPEN)
    # Kept as the owner said it ("by Friday"); small models get date arithmetic wrong.
    due: Mapped[str | None] = mapped_column(String(MAX_DUE_LENGTH))
    # The same due date worked out in code, so reminders can use it; None when too vague.
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the reminder was sent (or claimed for sending), so it is sent only once.
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What Grove itself should do when the task is due ("tell me a joke"); None means a plain
    # reminder for the owner.
    instruction: Mapped[str | None] = mapped_column(String(MAX_INSTRUCTION_LENGTH))
    source_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
