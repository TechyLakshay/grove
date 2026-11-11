"""Telegram bot: lets the owner chat with Grove from their phone.

It runs inside the API process (started by `grove/api/app.py`) and uses long polling,
so Grove needs no public URL.
"""

import html
import re

from telegram import Update
from telegram.constants import ChatAction, MessageLimit, ParseMode
from telegram.error import BadRequest
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from grove.api.chat import ChatService
from grove.core.database import Channel, Memory
from grove.core.logging import get_logger
from grove.memory.preferences import PreferenceProfile
from grove.memory.service import MemoryService

logger = get_logger(__name__)

WELCOME_REPLY = (
    "Hi, I'm Grove. Send me a message to chat.\n"
    "/new starts a fresh conversation, /memory shows what I remember, "
    "/forget removes something."
)
NOTHING_REMEMBERED_REPLY = "I don't remember anything about you yet."
FORGET_USAGE_REPLY = (
    "Tell me what to forget: /forget <preference key> (e.g. /forget reply_length) "
    "or /forget <memory number> from /memory."
)
FORGOTTEN_REPLY = "Done, I've forgotten {item}."
NOT_FOUND_REPLY = "I couldn't find {item} to forget."
NEW_CONVERSATION_REPLY = "Started a new conversation."
PRIVATE_BOT_REPLY = "Sorry, this is a private bot."
OWNER_SETUP_REPLY = (
    "Your Telegram user ID is {user_id}. To make this bot yours, set "
    "TELEGRAM_OWNER_ID={user_id} in .env and restart Grove."
)
EMPTY_REPLY = "(The model returned an empty reply.)"

# Leaves room for the HTML tags added when a piece is formatted.
TELEGRAM_PIECE_LENGTH = MessageLimit.MAX_TEXT_LENGTH - 500
# Markdown the models commonly write, matched after HTML escaping.
CODE_BLOCK = re.compile(r"```[\w+-]*\n?(.*?)```", re.DOTALL)
INLINE_CODE = re.compile(r"`([^`\n]+)`")
BOLD = re.compile(r"\*\*(.+?)\*\*")
HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
BULLET = re.compile(r"^(\s*)[-*]\s+", re.MULTILINE)
ERROR_REPLY = "Sorry, something went wrong. Please try again."


def split_message(text: str, limit: int = MessageLimit.MAX_TEXT_LENGTH) -> list[str]:
    """Split text into pieces Telegram accepts, breaking at line ends where possible."""
    pieces: list[str] = []
    while len(text) > limit:
        break_at = text.rfind("\n", 0, limit)
        # No line break in range: cut at the limit instead of sending nothing.
        if break_at <= 0:
            break_at = limit
        pieces.append(text[:break_at])
        text = text[break_at:].lstrip("\n")
    if text:
        pieces.append(text)
    return pieces


def markdown_to_telegram_html(text: str) -> str:
    """Turn the model's Markdown into the small set of HTML tags Telegram can display."""
    # Escape first, so text like "a < b" can never be read as an HTML tag.
    formatted = html.escape(text, quote=False)
    formatted = CODE_BLOCK.sub(r"<pre>\1</pre>", formatted)
    formatted = INLINE_CODE.sub(r"<code>\1</code>", formatted)
    formatted = BOLD.sub(r"<b>\1</b>", formatted)
    formatted = HEADING.sub(r"<b>\1</b>", formatted)
    return BULLET.sub(r"\1• ", formatted)


def format_memory_overview(profile: PreferenceProfile, memories: list[Memory]) -> str:
    """Describe what Grove remembers, with numbers the owner can pass to /forget."""
    if not profile.current and not memories:
        return NOTHING_REMEMBERED_REPLY
    lines = ["Here's what I remember about you."]
    if profile.current:
        lines += ["", "Preferences:"]
        lines += [f"- {item.key}: {item.value}" for item in profile.current]
    if memories:
        lines += ["", "Recent memories:"]
        lines += [f"#{memory.id} {memory.content}" for memory in memories]
    lines += ["", "Use /forget <key> or /forget <number> to remove something."]
    return "\n".join(lines)


class TelegramBot:
    """Receives the owner's Telegram messages and answers them through ChatService."""

    def __init__(
        self,
        token: str,
        owner_id: int | None,
        chat_service: ChatService,
        memory_service: MemoryService,
    ) -> None:
        """Set up the bot and its handlers. Nothing connects to Telegram until `start()`."""
        self._owner_id = owner_id
        self._chat_service = chat_service
        self._memory_service = memory_service
        self._application = Application.builder().token(token).build()
        self._application.add_handler(CommandHandler("start", self.handle_start))
        self._application.add_handler(CommandHandler("new", self.handle_new))
        self._application.add_handler(CommandHandler("memory", self.handle_memory))
        self._application.add_handler(CommandHandler("forget", self.handle_forget))
        text_messages = filters.TEXT & ~filters.COMMAND
        self._application.add_handler(MessageHandler(text_messages, self.handle_message))
        self._application.add_error_handler(self.handle_error)

    async def start(self) -> None:
        """Connect to Telegram and start receiving messages in the background."""
        await self._application.initialize()
        await self._application.start()
        await self._application.updater.start_polling()
        logger.info("telegram_bot_started", owner_set=self._owner_id is not None)

    async def stop(self) -> None:
        """Stop receiving messages and disconnect."""
        await self._application.updater.stop()
        await self._application.stop()
        await self._application.shutdown()

    async def handle_start(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Greet the owner."""
        if await self._reject_if_not_owner(update):
            return
        await update.message.reply_text(WELCOME_REPLY)

    async def handle_new(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Start a fresh conversation, so old topics no longer reach the model."""
        if await self._reject_if_not_owner(update):
            return
        await self._chat_service.start_new_conversation(Channel.TELEGRAM)
        await update.message.reply_text(NEW_CONVERSATION_REPLY)

    async def handle_memory(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Show the owner's preferences and recent memories."""
        if await self._reject_if_not_owner(update):
            return
        owner_id = await self._chat_service.get_owner_id()
        profile = await self._memory_service.get_profile()
        memories = await self._memory_service.recent_memories(owner_id)
        for piece in split_message(format_memory_overview(profile, memories)):
            await update.message.reply_text(piece)

    async def handle_forget(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Forget a memory by its number, or a preference by its key."""
        if await self._reject_if_not_owner(update):
            return
        target = " ".join(context.args or []).strip().lstrip("#")
        if not target:
            await update.message.reply_text(FORGET_USAGE_REPLY)
            return
        if target.isdigit():
            owner_id = await self._chat_service.get_owner_id()
            forgotten = await self._memory_service.forget_memory(owner_id, int(target))
            item = f"memory #{target}"
        else:
            forgotten = await self._memory_service.forget_preference(target)
            item = f"your preference '{target}'"
        reply = FORGOTTEN_REPLY if forgotten else NOT_FOUND_REPLY
        await update.message.reply_text(reply.format(item=item))

    async def handle_message(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Answer a text message from the owner."""
        if await self._reject_if_not_owner(update):
            return
        await update.effective_chat.send_chat_action(ChatAction.TYPING)
        conversation_id = await self._chat_service.continue_latest_conversation(Channel.TELEGRAM)
        reply = await self._chat_service.reply(conversation_id, update.message.text)
        for piece in split_message(reply, TELEGRAM_PIECE_LENGTH) or [EMPTY_REPLY]:
            await self._send_formatted(update, piece)

    async def _send_formatted(self, update: Update, text: str) -> None:
        """Send text with bold, code, and bullets shown properly; plain text if that fails."""
        try:
            await update.message.reply_text(
                markdown_to_telegram_html(text), parse_mode=ParseMode.HTML
            )
        except BadRequest:
            # Telegram rejects badly nested formatting; the words matter more than the bold.
            logger.warning("telegram_formatting_rejected")
            await update.message.reply_text(text)

    async def handle_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Log any error from a handler and tell the owner something went wrong."""
        logger.error("telegram_handler_failed", error=repr(context.error))
        if isinstance(update, Update) and update.effective_message is not None:
            await update.effective_message.reply_text(ERROR_REPLY)

    async def _reject_if_not_owner(self, update: Update) -> bool:
        """Answer anyone who is not the owner, and return True if the message was rejected."""
        user_id = update.effective_user.id
        if user_id == self._owner_id:
            return False
        if self._owner_id is None:
            await update.message.reply_text(OWNER_SETUP_REPLY.format(user_id=user_id))
        else:
            logger.warning("telegram_message_from_stranger", user_id=user_id)
            await update.message.reply_text(PRIVATE_BOT_REPLY)
        return True
