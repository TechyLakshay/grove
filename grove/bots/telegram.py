"""Telegram bot: lets the owner chat with Grove from their phone.

It runs inside the API process (started by `grove/api/app.py`) and uses long polling,
so Grove needs no public URL.
"""

import html
import re

from telegram import (
    Bot,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)
from telegram.constants import ChatAction, MessageLimit, ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from grove.agent.approvals import ApprovalNotPendingError
from grove.api.chat import ApprovalRequest, ChatReply, ChatService
from grove.core.database import Channel, Memory, Task
from grove.core.logging import get_logger
from grove.memory.preferences import PreferenceProfile, about_me_for_prompt
from grove.memory.service import MemoryService
from grove.memory.tasks import (
    TaskService,
    format_task,
    format_timed_task,
    scheduled_actions,
    to_dos,
    upcoming_reminders,
)
from grove.tools.builtin.browser import BrowserClient
from grove.tools.registry import ToolError

logger = get_logger(__name__)

WELCOME_REPLY = (
    "Hi, I'm Grove. Send me a message to chat.\n"
    "/new starts a fresh conversation, /memory shows what I remember, "
    "/forget removes something, /tasks lists your open tasks, "
    "/reminders shows upcoming reminders, /schedules shows jobs I'll do at set times, "
    "/signin lets you sign Grove's browser in to a site (e.g. Amazon)."
)
NO_OPEN_TASKS_REPLY = "No open tasks. Tell me what you need to do and I'll keep track."
NO_REMINDERS_REPLY = 'No reminders coming up. Say e.g. "remind me at 6 pm to call mom".'
NO_SCHEDULES_REPLY = 'No scheduled jobs. Say e.g. "send me a joke at 5:19".'
TASK_NUMBER_USAGE_REPLY = "Tell me which task by its number from /tasks, e.g. /{command} 3."
TASK_CLOSED_REPLY = "{verb} #{task_id}."
TASK_NOT_FOUND_REPLY = "I couldn't find an open task #{task_id}."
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
NO_SIGNED_IN_SITES_REPLY = (
    "No sites are set up for signing in. Add them to .env, e.g. LOGGED_IN_SITES=amazon.in, "
    "then restart Grove and the browser (docker compose up -d browser)."
)
SITE_NOT_ALLOWED_REPLY = "{site} is not in LOGGED_IN_SITES ({sites})."
SIGN_IN_REPLY = (
    "I've opened {site} in my browser. On your computer, open {viewer} and click Connect. "
    "Sign in there yourself (password and OTP); I never see them. When you're signed in, "
    "just close that page. You can also open it any time to watch what I'm doing."
)
# Button data looks like "approval:12:yes"; Telegram allows at most 64 bytes.
APPROVAL_BUTTON_PREFIX = "approval"
APPROVE_ANSWER = "yes"
REJECT_ANSWER = "no"
APPROVAL_BUTTON_PATTERN = rf"^{APPROVAL_BUTTON_PREFIX}:\d+:({APPROVE_ANSWER}|{REJECT_ANSWER})$"
APPROVAL_PROMPT = "🔐 Grove wants to:\n{summary}\n\nApprove?"
APPROVED_LABEL = "✅ Approved"
REJECTED_LABEL = "❌ Rejected"
DECIDED_TEMPLATE = "🔐 {summary}\n\n{outcome}"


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
    about_me = about_me_for_prompt(profile)
    if about_me is None and not profile.current and not memories:
        return NOTHING_REMEMBERED_REPLY
    lines = ["Here's what I remember about you."]
    if about_me is not None:
        lines += ["", "About you (you wrote this in user.md):", about_me]
    if profile.current:
        lines += ["", "Preferences:"]
        lines += [f"- {item.key}: {item.value}" for item in profile.current]
    if memories:
        lines += ["", "Recent memories:"]
        lines += [f"#{memory.id} {memory.content}" for memory in memories]
    lines += ["", "Use /forget <key> or /forget <number> to remove something."]
    return "\n".join(lines)


def approval_buttons(approval_id: int) -> InlineKeyboardMarkup:
    """The ✅ Approve and ❌ Reject buttons for one approval request."""
    button_data = f"{APPROVAL_BUTTON_PREFIX}:{approval_id}"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Approve", callback_data=f"{button_data}:{APPROVE_ANSWER}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"{button_data}:{REJECT_ANSWER}"),
            ]
        ]
    )


class TelegramNotifier:
    """Sends the owner a message Grove starts itself (reminders, morning brief).

    Used by the background worker, which runs apart from the bot that answers messages, so it
    only sends and never receives.
    """

    def __init__(self, token: str, owner_id: int) -> None:
        """Send as the given bot, to the owner's private chat (its ID is the owner's user ID)."""
        self._bot = Bot(token)
        self._owner_id = owner_id

    async def send(self, text: str) -> None:
        """Send text to the owner, with formatting, falling back to plain text."""
        async with self._bot:
            for piece in split_message(text, TELEGRAM_PIECE_LENGTH):
                await self._send_piece(piece)

    async def send_reply(self, reply: ChatReply) -> None:
        """Send a whole Grove reply: its text, pictures, and Approve/Reject prompts.

        A button pressed here is handled by the bot in the server process, which continues
        the run from its saved checkpoint.
        """
        async with self._bot:
            for piece in split_message(reply.text, TELEGRAM_PIECE_LENGTH):
                await self._send_piece(piece)
            for attachment in reply.attachments:
                await self._bot.send_photo(
                    self._owner_id, attachment.image, caption=attachment.caption
                )
            for request in reply.approvals:
                await self._send_approval_request(request)

    async def _send_approval_request(self, request: ApprovalRequest) -> None:
        """Ask the owner to approve one action, with a preview picture if there is one."""
        prompt = APPROVAL_PROMPT.format(summary=request.summary)
        buttons = approval_buttons(request.approval_id)
        if request.preview is None:
            await self._bot.send_message(self._owner_id, prompt, reply_markup=buttons)
            return
        await self._bot.send_photo(
            self._owner_id, request.preview, caption=prompt, reply_markup=buttons
        )

    async def _send_piece(self, piece: str) -> None:
        """Send one piece, as formatted HTML if Telegram accepts it."""
        try:
            await self._bot.send_message(
                self._owner_id, markdown_to_telegram_html(piece), parse_mode=ParseMode.HTML
            )
        except BadRequest:
            logger.warning("telegram_formatting_rejected")
            await self._bot.send_message(self._owner_id, piece)


class TelegramBot:
    """Receives the owner's Telegram messages and answers them through ChatService."""

    def __init__(
        self,
        token: str,
        owner_id: int | None,
        chat_service: ChatService,
        memory_service: MemoryService,
        task_service: TaskService,
        browser_client: BrowserClient | None = None,
        viewer_url: str = "",
    ) -> None:
        """Set up the bot and its handlers. Nothing connects to Telegram until `start()`."""
        self._owner_id = owner_id
        self._chat_service = chat_service
        self._memory_service = memory_service
        self._task_service = task_service
        self._browser_client = browser_client
        self._viewer_url = viewer_url
        self._application = Application.builder().token(token).build()
        self._application.add_handler(CommandHandler("start", self.handle_start))
        self._application.add_handler(CommandHandler("new", self.handle_new))
        self._application.add_handler(CommandHandler("memory", self.handle_memory))
        self._application.add_handler(CommandHandler("forget", self.handle_forget))
        self._application.add_handler(CommandHandler("tasks", self.handle_tasks))
        self._application.add_handler(CommandHandler("reminders", self.handle_reminders))
        self._application.add_handler(CommandHandler("schedules", self.handle_schedules))
        self._application.add_handler(CommandHandler("done", self.handle_done))
        self._application.add_handler(CommandHandler("drop", self.handle_drop))
        self._application.add_handler(CommandHandler("signin", self.handle_signin))
        text_messages = filters.TEXT & ~filters.COMMAND
        self._application.add_handler(MessageHandler(text_messages, self.handle_message))
        self._application.add_handler(
            CallbackQueryHandler(self.handle_approval_button, pattern=APPROVAL_BUTTON_PATTERN)
        )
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

    async def handle_signin(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Open a site's page in Grove's signed-in browser, for the owner to sign in themselves."""
        if await self._reject_if_not_owner(update):
            return
        sites = self._browser_client.signed_in_sites if self._browser_client else []
        if not sites:
            await update.message.reply_text(NO_SIGNED_IN_SITES_REPLY)
            return
        site = context.args[0].lower() if context.args else sites[0]
        if site not in sites:
            await update.message.reply_text(
                SITE_NOT_ALLOWED_REPLY.format(site=site, sites=", ".join(sites))
            )
            return
        try:
            await self._browser_client.show_to_owner(f"https://www.{site}/")
        except ToolError as error:
            await update.message.reply_text(f"I couldn't open the browser: {error}")
            return
        await update.message.reply_text(SIGN_IN_REPLY.format(site=site, viewer=self._viewer_url))

    async def handle_tasks(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the owner's open tasks."""
        if await self._reject_if_not_owner(update):
            return
        tasks = to_dos(await self._open_tasks())
        if not tasks:
            await update.message.reply_text(NO_OPEN_TASKS_REPLY)
            return
        clock = self._task_service.clock
        lines = ["Your open tasks:"] + [format_task(task, clock) for task in tasks]
        lines.append("Use /done <number> when one is finished, or /drop <number> to remove it.")
        await self._send_lines(update, lines)

    async def handle_reminders(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the reminders still to come, soonest first."""
        if await self._reject_if_not_owner(update):
            return
        reminders = upcoming_reminders(await self._open_tasks())
        if not reminders:
            await update.message.reply_text(NO_REMINDERS_REPLY)
            return
        clock = self._task_service.clock
        lines = ["⏰ Upcoming reminders:"] + [format_timed_task(task, clock) for task in reminders]
        lines.append("Use /drop <number> to cancel one.")
        await self._send_lines(update, lines)

    async def handle_schedules(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the jobs Grove will do itself, soonest first."""
        if await self._reject_if_not_owner(update):
            return
        jobs = scheduled_actions(await self._open_tasks())
        if not jobs:
            await update.message.reply_text(NO_SCHEDULES_REPLY)
            return
        clock = self._task_service.clock
        lines = ["🤖 Scheduled jobs:"] + [format_timed_task(task, clock) for task in jobs]
        lines.append("Use /drop <number> to cancel one.")
        await self._send_lines(update, lines)

    async def _open_tasks(self) -> list[Task]:
        """The owner's open tasks: to-dos, reminders, and scheduled jobs."""
        owner_id = await self._chat_service.get_owner_id()
        return await self._task_service.open_tasks(owner_id)

    async def _send_lines(self, update: Update, lines: list[str]) -> None:
        """Send a list as one message, split if it is too long for Telegram."""
        for piece in split_message("\n".join(lines)):
            await update.message.reply_text(piece)

    async def handle_done(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Mark a task done by its number."""
        await self._close_task(update, context, "done")

    async def handle_drop(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Cancel a task by its number."""
        await self._close_task(update, context, "drop")

    async def _close_task(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, command: str
    ) -> None:
        """Handle /done and /drop: check the number, then close that task."""
        if await self._reject_if_not_owner(update):
            return
        argument = " ".join(context.args or []).strip().lstrip("#")
        if not argument.isdigit():
            await update.message.reply_text(TASK_NUMBER_USAGE_REPLY.format(command=command))
            return
        task_id = int(argument)
        owner_id = await self._chat_service.get_owner_id()
        if command == "done":
            closed = await self._task_service.complete_task(owner_id, task_id)
            verb = "Nice work, marked done"
        else:
            closed = await self._task_service.cancel_task(owner_id, task_id)
            verb = "Removed"
        reply = TASK_CLOSED_REPLY if closed else TASK_NOT_FOUND_REPLY
        await update.message.reply_text(reply.format(verb=verb, task_id=task_id))

    async def handle_message(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Answer a text message from the owner."""
        if await self._reject_if_not_owner(update):
            return
        await update.effective_chat.send_chat_action(ChatAction.TYPING)
        conversation_id = await self._chat_service.continue_latest_conversation(Channel.TELEGRAM)
        reply = await self._chat_service.reply(conversation_id, update.message.text)
        await self._send_reply(update.message, reply)

    async def handle_approval_button(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Record the owner's ✅ or ❌ on an action, then continue Grove's reply."""
        query = update.callback_query
        if query.from_user.id != self._owner_id:
            logger.warning("telegram_approval_from_stranger", user_id=query.from_user.id)
            await query.answer(PRIVATE_BOT_REPLY)
            return
        # Stops the button's loading spinner straight away.
        await query.answer()
        _, approval_id, answer = query.data.split(":")
        try:
            approval = await self._chat_service.decide(int(approval_id), answer == APPROVE_ANSWER)
        except ApprovalNotPendingError as error:
            old_text = query.message.caption if query.message.photo else query.message.text
            await self._replace_prompt(query, f"{old_text}\n\n{error}")
            return
        outcome = APPROVED_LABEL if answer == APPROVE_ANSWER else REJECTED_LABEL
        # The buttons are removed, so the message shows what was decided.
        await self._replace_prompt(
            query, DECIDED_TEMPLATE.format(summary=approval.summary, outcome=outcome)
        )
        await query.message.chat.send_action(ChatAction.TYPING)
        await self._send_reply(query.message, await self._chat_service.continue_after(approval))

    async def _replace_prompt(self, query: CallbackQuery, text: str) -> None:
        """Replace an approval prompt's words (and drop its buttons); photos have a caption."""
        if query.message.photo:
            await query.edit_message_caption(caption=text)
            return
        await query.edit_message_text(text)

    async def _send_reply(self, message: Message, reply: ChatReply) -> None:
        """Send Grove's text, then one Approve/Reject prompt per action it wants to take."""
        if reply.text or not (reply.approvals or reply.attachments):
            for piece in split_message(reply.text, TELEGRAM_PIECE_LENGTH) or [EMPTY_REPLY]:
                await self._send_formatted(message, piece)
        for attachment in reply.attachments:
            await message.reply_photo(attachment.image, caption=attachment.caption)
        for request in reply.approvals:
            await self._send_approval_request(message, request)

    async def _send_approval_request(self, message: Message, request: ApprovalRequest) -> None:
        """Ask the owner to approve one action, with ✅ and ❌ buttons."""
        buttons = approval_buttons(request.approval_id)
        prompt = APPROVAL_PROMPT.format(summary=request.summary)
        if request.preview is None:
            await message.reply_text(prompt, reply_markup=buttons)
            return
        # The screenshot shows exactly what will be clicked or typed into, marked in red.
        await message.reply_photo(request.preview, caption=prompt, reply_markup=buttons)

    async def _send_formatted(self, message: Message, text: str) -> None:
        """Send text with bold, code, and bullets shown properly; plain text if that fails."""
        try:
            await message.reply_text(markdown_to_telegram_html(text), parse_mode=ParseMode.HTML)
        except BadRequest:
            # Telegram rejects badly nested formatting; the words matter more than the bold.
            logger.warning("telegram_formatting_rejected")
            await message.reply_text(text)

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
