"""Saving chat messages and loading the recent history of a conversation."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import Channel, Conversation, Message, MessageRole, User

# How many earlier messages the model sees. More gives better context but costs more tokens.
HISTORY_MESSAGE_LIMIT = 20
OWNER_NAME = "Owner"


class ConversationNotFoundError(Exception):
    """No conversation has the given ID."""


class ConversationStore:
    """Reads and writes users, conversations, and messages."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Use the given factory to open a short database session for each operation."""
        self._session_factory = session_factory

    async def get_or_create_owner(self) -> User:
        """Return Grove's owner, creating the user on first use."""
        # Grove has a single owner for now; the first user is the owner.
        async with self._session_factory() as session:
            owner = await session.scalar(select(User).order_by(User.id).limit(1))
            if owner is not None:
                return owner
            owner = User(name=OWNER_NAME)
            session.add(owner)
            await session.commit()
            return owner

    async def start_conversation(self, user_id: int, channel: Channel) -> Conversation:
        """Create a new, empty conversation."""
        async with self._session_factory() as session:
            conversation = Conversation(user_id=user_id, channel=channel)
            session.add(conversation)
            await session.commit()
            return conversation

    async def latest_conversation(self, user_id: int, channel: Channel) -> Conversation | None:
        """Return the user's most recently started conversation on a channel, if any."""
        newest_first = (
            select(Conversation)
            .where(Conversation.user_id == user_id, Conversation.channel == channel)
            .order_by(Conversation.id.desc())
            .limit(1)
        )
        async with self._session_factory() as session:
            return await session.scalar(newest_first)

    async def get_conversation(self, conversation_id: int) -> Conversation:
        """Return a conversation, or raise if it does not exist."""
        async with self._session_factory() as session:
            conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise ConversationNotFoundError(f"Conversation {conversation_id} does not exist.")
        return conversation

    async def add_message(self, conversation_id: int, role: MessageRole, content: str) -> Message:
        """Save one message to a conversation and return it (with its new ID)."""
        async with self._session_factory() as session:
            message = Message(conversation_id=conversation_id, role=role, content=content)
            session.add(message)
            await session.commit()
            return message

    async def recent_messages(
        self, conversation_id: int, limit: int = HISTORY_MESSAGE_LIMIT
    ) -> list[Message]:
        """Return the last `limit` messages of a conversation, oldest first."""
        newest_first = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            messages = (await session.scalars(newest_first)).all()
        return list(reversed(messages))
