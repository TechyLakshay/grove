"""Tests for the Telegram bot, using fake Telegram updates and a fake chat service."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from grove.bots.telegram import (
    NEW_CONVERSATION_REPLY,
    PRIVATE_BOT_REPLY,
    TelegramBot,
    split_message,
)
from grove.core.database import Channel

OWNER_ID = 1001
STRANGER_ID = 2002
# Telegram checks only the token's shape until the bot connects, so a fake one works offline.
FAKE_TOKEN = "123456:fake-token-for-tests"


class FakeChatService:
    """Stands in for ChatService and records what the bot asked it to do."""

    def __init__(self, reply: str = "Hello from Grove") -> None:
        """Answer every message with the given reply."""
        self.reply_text = reply
        self.received_messages: list[str] = []
        self.new_conversation_channels: list[Channel] = []

    async def continue_latest_conversation(self, channel: Channel) -> int:
        """Pretend conversation 1 is the latest one."""
        return 1

    async def start_new_conversation(self, channel: Channel) -> int:
        """Record that a new conversation was started."""
        self.new_conversation_channels.append(channel)
        return 2

    async def reply(self, conversation_id: int, user_message: str) -> str:
        """Record the message and return the fixed reply."""
        self.received_messages.append(user_message)
        return self.reply_text


def make_update(user_id: int, text: str = "hi") -> SimpleNamespace:
    """A fake Telegram update with a message from the given user."""
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(send_chat_action=AsyncMock()),
        message=SimpleNamespace(text=text, reply_text=AsyncMock()),
    )


def sent_replies(update: SimpleNamespace) -> list[str]:
    """The texts the bot replied with."""
    return [call.args[0] for call in update.message.reply_text.call_args_list]


def make_bot(chat_service: FakeChatService, owner_id: int | None = OWNER_ID) -> TelegramBot:
    """A bot wired to the fake chat service."""
    return TelegramBot(FAKE_TOKEN, owner_id, chat_service)


async def test_owner_message_gets_the_model_reply() -> None:
    """The owner's message goes to ChatService and the reply comes back."""
    chat_service = FakeChatService()
    update = make_update(OWNER_ID, "what's up?")

    await make_bot(chat_service).handle_message(update, None)

    assert chat_service.received_messages == ["what's up?"]
    assert sent_replies(update) == ["Hello from Grove"]


async def test_stranger_is_turned_away() -> None:
    """Anyone other than the owner gets a refusal, and nothing reaches the model."""
    chat_service = FakeChatService()
    update = make_update(STRANGER_ID)

    await make_bot(chat_service).handle_message(update, None)

    assert chat_service.received_messages == []
    assert sent_replies(update) == [PRIVATE_BOT_REPLY]


async def test_without_owner_the_bot_tells_people_their_id() -> None:
    """Before an owner is set, the bot only replies with the sender's Telegram ID."""
    chat_service = FakeChatService()
    update = make_update(STRANGER_ID)

    await make_bot(chat_service, owner_id=None).handle_message(update, None)

    assert chat_service.received_messages == []
    assert f"TELEGRAM_OWNER_ID={STRANGER_ID}" in sent_replies(update)[0]


async def test_new_command_starts_a_telegram_conversation() -> None:
    """/new starts a fresh Telegram conversation."""
    chat_service = FakeChatService()
    update = make_update(OWNER_ID, "/new")

    await make_bot(chat_service).handle_new(update, None)

    assert chat_service.new_conversation_channels == [Channel.TELEGRAM]
    assert sent_replies(update) == [NEW_CONVERSATION_REPLY]


async def test_long_reply_is_sent_in_pieces() -> None:
    """A reply longer than Telegram's limit arrives as several messages."""
    chat_service = FakeChatService(reply="x" * 5000)
    update = make_update(OWNER_ID)

    await make_bot(chat_service).handle_message(update, None)

    assert [len(reply) for reply in sent_replies(update)] == [4096, 904]


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("short", 10, ["short"]),
        ("", 10, []),
        ("line one\nline two", 12, ["line one", "line two"]),
        ("abcdefghij", 4, ["abcd", "efgh", "ij"]),
    ],
)
def test_split_message(text: str, limit: int, expected: list[str]) -> None:
    """Text is split at line breaks when possible, otherwise at the limit."""
    assert split_message(text, limit=limit) == expected
