"""Tests for the Telegram bot, using fake Telegram updates and a fake chat service."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.constants import ParseMode
from telegram.error import BadRequest

from grove.bots.telegram import (
    FORGET_USAGE_REPLY,
    NEW_CONVERSATION_REPLY,
    PRIVATE_BOT_REPLY,
    TELEGRAM_PIECE_LENGTH,
    TelegramBot,
    markdown_to_telegram_html,
    split_message,
)
from grove.core.database import Channel
from grove.memory.preferences import Preference, PreferenceProfile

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

    async def get_owner_id(self) -> int:
        """Pretend the owner is user 1."""
        return 1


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


class FakeMemoryService:
    """Stands in for MemoryService with one preference and one memory."""

    def __init__(self) -> None:
        """Start with a known preference and memory."""
        self.profile = PreferenceProfile(current=[Preference(key="drink", value="tea")])
        self.memories = [SimpleNamespace(id=7, content="Owner's sister lives in Pune")]

    async def get_profile(self) -> PreferenceProfile:
        """Return the fake profile."""
        return self.profile

    async def recent_memories(self, user_id: int) -> list[SimpleNamespace]:
        """Return the fake memories."""
        return self.memories

    async def forget_memory(self, user_id: int, memory_id: int) -> bool:
        """Forget a memory if the ID matches."""
        found = any(memory.id == memory_id for memory in self.memories)
        self.memories = [memory for memory in self.memories if memory.id != memory_id]
        return found

    async def forget_preference(self, key: str) -> bool:
        """Forget a preference if the key matches."""
        found = self.profile.find(key) is not None
        self.profile = PreferenceProfile(
            current=[item for item in self.profile.current if item.key != key]
        )
        return found


def make_bot(
    chat_service: FakeChatService,
    owner_id: int | None = OWNER_ID,
    memory_service: FakeMemoryService | None = None,
) -> TelegramBot:
    """A bot wired to the fake services."""
    return TelegramBot(FAKE_TOKEN, owner_id, chat_service, memory_service or FakeMemoryService())


def with_args(*args: str) -> SimpleNamespace:
    """A fake handler context carrying command arguments, like `/forget drink`."""
    return SimpleNamespace(args=list(args))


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

    assert [len(reply) for reply in sent_replies(update)] == [
        TELEGRAM_PIECE_LENGTH,
        5000 - TELEGRAM_PIECE_LENGTH,
    ]


async def test_reply_markdown_is_shown_as_formatting() -> None:
    """**bold** from the model is sent as Telegram HTML, not as raw stars."""
    update = make_update(OWNER_ID)

    await make_bot(FakeChatService(reply="You did **great** today")).handle_message(update, None)

    call = update.message.reply_text.call_args
    assert call.args[0] == "You did <b>great</b> today"
    assert call.kwargs["parse_mode"] == ParseMode.HTML


async def test_rejected_formatting_falls_back_to_plain_text() -> None:
    """If Telegram refuses the formatted message, the plain text is sent instead."""
    update = make_update(OWNER_ID)
    update.message.reply_text.side_effect = [BadRequest("Can't parse entities"), None]

    await make_bot(FakeChatService(reply="**odd")).handle_message(update, None)

    assert sent_replies(update) == ["**odd", "**odd"]
    assert "parse_mode" not in update.message.reply_text.call_args.kwargs


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("**Plan** for today", "<b>Plan</b> for today"),
        ("## Heading", "<b>Heading</b>"),
        ("- first\n* second", "• first\n• second"),
        ("use `uv sync` now", "use <code>uv sync</code> now"),
        ("```python\nprint(1)\n```", "<pre>print(1)\n</pre>"),
        ("1 < 2 & 3 > 2", "1 &lt; 2 &amp; 3 &gt; 2"),
        ("snake_case_name stays", "snake_case_name stays"),
    ],
)
def test_markdown_to_telegram_html(markdown: str, expected: str) -> None:
    """Common Markdown becomes Telegram HTML, and special characters are escaped."""
    assert markdown_to_telegram_html(markdown) == expected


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


async def test_memory_command_lists_what_grove_knows() -> None:
    """/memory shows preferences and numbered memories."""
    update = make_update(OWNER_ID, "/memory")

    await make_bot(FakeChatService()).handle_memory(update, None)

    overview = sent_replies(update)[0]
    assert "- drink: tea" in overview
    assert "#7 Owner's sister lives in Pune" in overview


async def test_forget_by_number_removes_a_memory() -> None:
    """/forget 7 deletes memory #7."""
    memory_service = FakeMemoryService()
    update = make_update(OWNER_ID, "/forget 7")

    await make_bot(FakeChatService(), memory_service=memory_service).handle_forget(
        update, with_args("7")
    )

    assert memory_service.memories == []
    assert "forgotten memory #7" in sent_replies(update)[0]


async def test_forget_by_key_removes_a_preference() -> None:
    """/forget drink deletes the drink preference."""
    memory_service = FakeMemoryService()
    update = make_update(OWNER_ID, "/forget drink")

    await make_bot(FakeChatService(), memory_service=memory_service).handle_forget(
        update, with_args("drink")
    )

    assert memory_service.profile.current == []
    assert "forgotten your preference 'drink'" in sent_replies(update)[0]


async def test_forget_without_argument_explains_usage() -> None:
    """/forget on its own tells the owner how to use it."""
    update = make_update(OWNER_ID, "/forget")

    await make_bot(FakeChatService()).handle_forget(update, with_args())

    assert sent_replies(update) == [FORGET_USAGE_REPLY]


async def test_stranger_cannot_read_memories() -> None:
    """Only the owner can see what Grove remembers."""
    update = make_update(STRANGER_ID, "/memory")

    await make_bot(FakeChatService()).handle_memory(update, None)

    assert sent_replies(update) == [PRIVATE_BOT_REPLY]
