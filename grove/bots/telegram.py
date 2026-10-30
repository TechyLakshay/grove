"""Telegram bot: lets the owner chat with Grove from their phone.

It runs inside the API process (started by `grove/api/app.py`) and uses long polling,
so Grove needs no public URL.
"""

from telegram import Update
from telegram.constants import ChatAction, MessageLimit
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from grove.api.chat import ChatService
from grove.core.database import Channel
from grove.core.logging import get_logger

logger = get_logger(__name__)

WELCOME_REPLY = "Hi, I'm Grove. Send me a message to chat. Use /new to start a fresh conversation."
NEW_CONVERSATION_REPLY = "Started a new conversation."
PRIVATE_BOT_REPLY = "Sorry, this is a private bot."
OWNER_SETUP_REPLY = (
    "Your Telegram user ID is {user_id}. To make this bot yours, set "
    "TELEGRAM_OWNER_ID={user_id} in .env and restart Grove."
)
EMPTY_REPLY = "(The model returned an empty reply.)"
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


class TelegramBot:
    """Receives the owner's Telegram messages and answers them through ChatService."""

    def __init__(self, token: str, owner_id: int | None, chat_service: ChatService) -> None:
        """Set up the bot and its handlers. Nothing connects to Telegram until `start()`."""
        self._owner_id = owner_id
        self._chat_service = chat_service
        self._application = Application.builder().token(token).build()
        self._application.add_handler(CommandHandler("start", self.handle_start))
        self._application.add_handler(CommandHandler("new", self.handle_new))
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

    async def handle_message(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Answer a text message from the owner."""
        if await self._reject_if_not_owner(update):
            return
        await update.effective_chat.send_chat_action(ChatAction.TYPING)
        conversation_id = await self._chat_service.continue_latest_conversation(Channel.TELEGRAM)
        reply = await self._chat_service.reply(conversation_id, update.message.text)
        for piece in split_message(reply) or [EMPTY_REPLY]:
            await update.message.reply_text(piece)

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
