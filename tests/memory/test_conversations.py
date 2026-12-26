"""Tests for saving messages and loading conversation history."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import Channel, MessageRole
from grove.memory.conversations import ConversationNotFoundError, ConversationStore
from grove.memory.schedules import SCHEDULED_ACTION_PREFIX


@pytest.fixture
def conversation_store(
    database_session_factory: async_sessionmaker[AsyncSession],
) -> ConversationStore:
    """A store on the test database."""
    return ConversationStore(database_session_factory)


async def test_owner_is_created_once(conversation_store: ConversationStore) -> None:
    """Asking for the owner twice returns the same user."""
    first = await conversation_store.get_or_create_owner()
    second = await conversation_store.get_or_create_owner()

    assert first.id == second.id


async def test_recent_messages_are_the_last_ones_oldest_first(
    conversation_store: ConversationStore,
) -> None:
    """Only the newest messages are loaded, in the order they were written."""
    owner = await conversation_store.get_or_create_owner()
    conversation = await conversation_store.start_conversation(owner.id, Channel.API)
    for number in range(5):
        await conversation_store.add_message(conversation.id, MessageRole.USER, f"message {number}")

    messages = await conversation_store.recent_messages(conversation.id, limit=3)

    assert [message.content for message in messages] == ["message 2", "message 3", "message 4"]


async def test_conversations_do_not_mix(conversation_store: ConversationStore) -> None:
    """History only includes messages from the asked-for conversation."""
    owner = await conversation_store.get_or_create_owner()
    first = await conversation_store.start_conversation(owner.id, Channel.API)
    second = await conversation_store.start_conversation(owner.id, Channel.TELEGRAM)
    await conversation_store.add_message(first.id, MessageRole.USER, "for the first")
    await conversation_store.add_message(second.id, MessageRole.USER, "for the second")

    messages = await conversation_store.recent_messages(first.id)

    assert [message.content for message in messages] == ["for the first"]


async def test_missing_conversation_raises(conversation_store: ConversationStore) -> None:
    """Asking for a conversation that does not exist gives a clear error."""
    with pytest.raises(ConversationNotFoundError, match="999"):
        await conversation_store.get_conversation(999)


async def test_owner_last_wrote_at_skips_grove_due_jobs_and_the_new_message(
    conversation_store: ConversationStore,
) -> None:
    """Only what the owner wrote before this message counts, in any chat."""
    owner = await conversation_store.get_or_create_owner()
    first = await conversation_store.start_conversation(owner.id, Channel.API)
    second = await conversation_store.start_conversation(owner.id, Channel.TELEGRAM)
    wrote = await conversation_store.add_message(first.id, MessageRole.USER, "bye")
    await conversation_store.add_message(
        first.id, MessageRole.USER, f"{SCHEDULED_ACTION_PREFIX}tell a joke"
    )
    await conversation_store.add_message(first.id, MessageRole.ASSISTANT, "A joke.")
    new = await conversation_store.add_message(second.id, MessageRole.USER, "hi again")

    assert await conversation_store.owner_last_wrote_at(owner.id, new.id) == wrote.created_at
    assert await conversation_store.owner_last_wrote_at(owner.id, wrote.id) is None
