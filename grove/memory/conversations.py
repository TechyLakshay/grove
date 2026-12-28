"""Saving chat messages and loading the recent history of a conversation."""

from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import (
    Channel,
    Conversation,
    Feedback,
    Message,
    MessageRole,
    Notification,
    Nudge,
    User,
    Vote,
)
from grove.memory.schedules import SCHEDULED_ACTION_PREFIX

# How many earlier messages the model sees. More gives better context but costs more tokens.
HISTORY_MESSAGE_LIMIT = 20
CONVERSATION_LIST_LIMIT = 30
NOTIFICATION_LIMIT = 30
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

    async def set_auto_approve(self, conversation_id: int, auto_approve: bool) -> None:
        """Turn the chat's Auto switch on or off (on: its actions run without asking)."""
        async with self._session_factory() as session:
            await session.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(auto_approve=auto_approve)
            )
            await session.commit()

    async def add_message(self, conversation_id: int, role: MessageRole, content: str) -> Message:
        """Save one message to a conversation and return it (with its new ID)."""
        async with self._session_factory() as session:
            message = Message(conversation_id=conversation_id, role=role, content=content)
            session.add(message)
            await session.commit()
            return message

    async def save_vote(self, user_id: int, message_id: int, vote: Vote) -> bool:
        """Save the owner's vote on one of Grove's replies; False if there is no such reply."""
        is_reply = (
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                Message.role == MessageRole.ASSISTANT,
                Conversation.user_id == user_id,
            )
        )
        values = {"vote": vote, "created_at": func.now()}
        save = (
            insert(Feedback)
            .values(message_id=message_id, **values)
            .on_conflict_do_update(index_elements=[Feedback.message_id], set_=values)
        )
        async with self._session_factory() as session:
            if await session.scalar(is_reply) is None:
                return False
            await session.execute(save)
            await session.commit()
        return True

    async def set_quiet(self, user_id: int, message_id: int, quiet: bool) -> bool:
        """Stop (or allow again) check-ins on a message's topic; False if it was no check-in."""
        statement = (
            update(Nudge)
            .where(Nudge.user_id == user_id, Nudge.message_id == message_id)
            .values(quiet=quiet)
        )
        async with self._session_factory() as session:
            changed = (await session.execute(statement)).rowcount
            await session.commit()
        return changed > 0

    async def quiet_choices(self, conversation_id: int) -> dict[int, bool]:
        """The check-ins in one conversation by message ID, and whether each topic is quiet."""
        statement = (
            select(Nudge.message_id, Nudge.quiet)
            .join(Message, Message.id == Nudge.message_id)
            .where(Message.conversation_id == conversation_id)
        )
        async with self._session_factory() as session:
            return {row.message_id: row.quiet for row in await session.execute(statement)}

    async def quiet_topics(self, user_id: int) -> list[str]:
        """What the owner doesn't want to hear about unasked."""
        statement = (
            select(func.coalesce(Nudge.topic, Nudge.message))
            .where(Nudge.user_id == user_id, Nudge.quiet)
            .order_by(Nudge.id)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def request_for(self, reply_id: int) -> Message | None:
        """The owner's message that a reply answers; None if Grove wrote unasked."""
        async with self._session_factory() as session:
            reply = await session.get(Message, reply_id)
            if reply is None:
                return None
            # What Grove sends unasked is always behind the bell too, with the same words.
            unasked = select(Notification.id).where(
                Notification.conversation_id == reply.conversation_id,
                Notification.text == reply.content,
            )
            if await session.scalar(unasked.limit(1)) is not None:
                return None
            return await session.scalar(
                select(Message)
                .where(
                    Message.conversation_id == reply.conversation_id,
                    Message.role == MessageRole.USER,
                    Message.id < reply_id,
                )
                .order_by(Message.id.desc())
                .limit(1)
            )

    async def votes(self, conversation_id: int) -> dict[int, Vote]:
        """The owner's votes in one conversation, by message ID."""
        statement = (
            select(Feedback.message_id, Feedback.vote)
            .join(Message, Message.id == Feedback.message_id)
            .where(Message.conversation_id == conversation_id)
        )
        async with self._session_factory() as session:
            return {row.message_id: row.vote for row in await session.execute(statement)}

    async def add_notification(self, conversation_id: int, text: str) -> None:
        """Put something Grove said unasked behind the bell of the web app."""
        owner_id = select(Conversation.user_id).where(Conversation.id == conversation_id)
        async with self._session_factory() as session:
            session.add(
                Notification(
                    user_id=owner_id.scalar_subquery(), conversation_id=conversation_id, text=text
                )
            )
            await session.commit()

    async def latest_notifications(self, user_id: int) -> tuple[list[Notification], int]:
        """The newest notifications, newest first, and how many are unread in total."""
        latest = (
            select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.id.desc())
            .limit(NOTIFICATION_LIMIT)
        )
        unread = select(func.count(Notification.id)).where(
            Notification.user_id == user_id, Notification.read_at.is_(None)
        )
        async with self._session_factory() as session:
            rows = list((await session.scalars(latest)).all())
            return rows, await session.scalar(unread) or 0

    async def mark_notifications_read(self, user_id: int, up_to_id: int) -> None:
        """Mark what the owner has seen as read; newer ones stay unread."""
        async with self._session_factory() as session:
            await session.execute(
                update(Notification)
                .where(
                    Notification.user_id == user_id,
                    Notification.id <= up_to_id,
                    Notification.read_at.is_(None),
                )
                .values(read_at=func.now())
            )
            await session.commit()

    async def latest_conversations(
        self, user_id: int, limit: int = CONVERSATION_LIST_LIMIT
    ) -> list[tuple[Conversation, str | None]]:
        """The owner's conversations, newest first, each with its first message from the owner."""
        first_message_ids = (
            select(func.min(Message.id).label("message_id"), Message.conversation_id)
            .where(Message.role == MessageRole.USER)
            .group_by(Message.conversation_id)
            .subquery()
        )
        statement = (
            select(Conversation, Message.content)
            .outerjoin(first_message_ids, first_message_ids.c.conversation_id == Conversation.id)
            .outerjoin(Message, Message.id == first_message_ids.c.message_id)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [(conversation, first_message) for conversation, first_message in rows]

    async def owner_message_ids(self, user_id: int, conversation_id: int | None) -> list[int]:
        """IDs of the owner's messages in one conversation (or in all, when None)."""
        statement = (
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == user_id, Message.role == MessageRole.USER)
        )
        if conversation_id is not None:
            statement = statement.where(Conversation.id == conversation_id)
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def delete_conversations(self, user_id: int, conversation_id: int | None) -> int:
        """Delete one of the owner's conversations (or all, when None); return how many.

        Their messages and waiting approvals go too (the database cascades). Memories and
        to-dos learned from them stay; they only lose the link to the message.
        """
        statement = delete(Conversation).where(Conversation.user_id == user_id)
        if conversation_id is not None:
            statement = statement.where(Conversation.id == conversation_id)
        async with self._session_factory() as session:
            deleted = (await session.execute(statement)).rowcount
            await session.commit()
        return deleted

    async def owner_last_wrote_at(self, user_id: int, before_message_id: int) -> datetime | None:
        """When the owner wrote their last message, in any chat, before the given one."""
        statement = (
            select(func.max(Message.created_at))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Conversation.user_id == user_id,
                Message.id < before_message_id,
                Message.role == MessageRole.USER,
                # Due jobs are saved as the owner's messages, but they didn't write them.
                ~Message.content.startswith(SCHEDULED_ACTION_PREFIX, autoescape=True),
            )
        )
        async with self._session_factory() as session:
            return await session.scalar(statement)

    async def recent_chat(self, user_id: int, since: datetime, limit: int) -> list[Message]:
        """The latest messages across all the owner's conversations, oldest first."""
        newest_first = (
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == user_id, Message.created_at >= since)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            messages = (await session.scalars(newest_first)).all()
        return list(reversed(messages))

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
