"""Tests for the database tables and Alembic migrations, run against a real test database."""

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from grove.core.database import (
    EMBEDDING_DIMENSIONS,
    Channel,
    Conversation,
    DatabaseUnavailableError,
    Memory,
    MemoryKind,
    Message,
    MessageRole,
    User,
    check_database_connection,
    create_database_engine,
)
from tests.conftest import make_alembic_config


async def add_conversation(session: AsyncSession) -> Conversation:
    """Save a fake user with one Telegram conversation."""
    user = User(name="Test Owner", telegram_user_id=111)
    session.add(user)
    await session.flush()
    conversation = Conversation(user_id=user.id, channel=Channel.TELEGRAM)
    session.add(conversation)
    await session.flush()
    return conversation


def test_migrations_match_table_classes(test_database_url: str) -> None:
    """The migrations create exactly the tables defined in grove/core/database.py."""
    # Fails if someone changed a table class but forgot `alembic revision --autogenerate`.
    command.check(make_alembic_config(test_database_url))


def test_migrations_can_be_undone_and_redone(test_database_url: str) -> None:
    """Downgrading to an empty database and upgrading again both work."""
    alembic_config = make_alembic_config(test_database_url)

    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")


async def test_messages_are_saved_and_read_back(database_session: AsyncSession) -> None:
    """Messages are stored with their role and get a creation time from the database."""
    conversation = await add_conversation(database_session)
    database_session.add_all(
        [
            Message(conversation_id=conversation.id, role=MessageRole.USER, content="Hi"),
            Message(conversation_id=conversation.id, role=MessageRole.ASSISTANT, content="Hello!"),
        ]
    )
    await database_session.commit()

    messages = (await database_session.scalars(select(Message).order_by(Message.id))).all()

    assert [(message.role, message.content) for message in messages] == [
        (MessageRole.USER, "Hi"),
        (MessageRole.ASSISTANT, "Hello!"),
    ]
    assert all(message.created_at is not None for message in messages)


async def test_roles_are_stored_as_readable_text(database_session: AsyncSession) -> None:
    """The role column holds "assistant", not the Python name "ASSISTANT"."""
    conversation = await add_conversation(database_session)
    database_session.add(
        Message(conversation_id=conversation.id, role=MessageRole.ASSISTANT, content="Hello!")
    )
    await database_session.commit()

    stored_role = await database_session.scalar(text("SELECT role FROM messages"))

    assert stored_role == "assistant"


async def test_deleting_a_conversation_deletes_its_messages(
    database_session: AsyncSession,
) -> None:
    """Messages never outlive their conversation."""
    conversation = await add_conversation(database_session)
    database_session.add(
        Message(conversation_id=conversation.id, role=MessageRole.USER, content="Hi")
    )
    await database_session.commit()

    await database_session.delete(conversation)
    await database_session.commit()

    assert await database_session.scalar(text("SELECT count(*) FROM messages")) == 0


async def test_telegram_user_id_is_unique(database_session: AsyncSession) -> None:
    """Two users cannot share a Telegram account."""
    database_session.add_all(
        [User(name="First", telegram_user_id=222), User(name="Second", telegram_user_id=222)]
    )

    with pytest.raises(IntegrityError):
        await database_session.commit()


async def test_unreachable_database_gives_a_clear_error() -> None:
    """A stopped Postgres is reported at startup with a hint on how to start it."""
    # Port 1 on localhost has nothing listening, so the connection is refused at once.
    engine = create_database_engine("postgresql+asyncpg://grove:fake-password@127.0.0.1:1/grove")

    with pytest.raises(DatabaseUnavailableError, match="docker compose up -d"):
        await check_database_connection(engine)


def make_vector(*leading_values: float) -> list[float]:
    """A full-size embedding that starts with the given values and is zero after them."""
    return [*leading_values, *[0.0] * (EMBEDDING_DIMENSIONS - len(leading_values))]


async def test_memories_are_found_by_similarity(database_session: AsyncSession) -> None:
    """Ordering by cosine distance puts the memory closest to the query first."""
    conversation = await add_conversation(database_session)
    contents_and_vectors = [
        ("likes tea", make_vector(1.0, 0.0)),
        ("lives in Pune", make_vector(0.0, 1.0)),
        ("likes green tea", make_vector(0.9, 0.1)),
    ]
    database_session.add_all(
        Memory(
            user_id=conversation.user_id, content=content, embedding=vector, kind=MemoryKind.FACT
        )
        for content, vector in contents_and_vectors
    )
    await database_session.commit()

    query_vector = make_vector(1.0, 0.05)
    closest_first = select(Memory.content).order_by(Memory.embedding.cosine_distance(query_vector))

    assert (await database_session.scalars(closest_first)).all() == [
        "likes tea",
        "likes green tea",
        "lives in Pune",
    ]
