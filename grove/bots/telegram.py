"""Telegram bot: lets the owner chat with Grove from their phone.

It runs inside the API process (started by `grove/api/app.py`) and uses long polling,
so Grove needs no public URL.
"""

import html
import re
from collections.abc import Sequence

from telegram import (
    Bot,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)
from telegram.constants import ChatAction, MessageLimit, ParseMode
from telegram.error import BadRequest, TelegramError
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
from grove.core.database import Channel, Memory, ScheduleKind, Vote
from grove.core.logging import get_logger
from grove.memory.preferences import SETUP_REQUEST, PreferenceProfile, about_me_for_prompt
from grove.memory.schedules import ScheduleService, format_schedule
from grove.memory.service import MemoryService
from grove.memory.todos import TodoService, format_todo
from grove.tools.builtin.browser import BrowserClient
from grove.tools.registry import ToolError

logger = get_logger(__name__)

WELCOME_REPLY = (
    "Hi, I'm Grove. Send me a message to chat.\n"
    "/setup lets me get to know you with a few questions, "
    "/new starts a fresh conversation, /memory shows what I remember, "
    "/forget removes something, /todos lists your to-dos, "
    "/reminders shows your reminders, /schedules shows jobs I do at set times, "
    "/signin lets you sign Grove's browser in to a site (e.g. Amazon)."
)
NO_OPEN_TODOS_REPLY = "No open to-dos. Tell me what you need to do and I'll keep track."
NO_REMINDERS_REPLY = 'No reminders set. Say e.g. "remind me every day at 9 pm to read".'
NO_SCHEDULES_REPLY = 'No scheduled jobs. Say e.g. "every morning at 7 tell me the weather".'
DONE_USAGE_REPLY = "Tell me which to-do by its number from /todos, e.g. /done 3."
DROP_USAGE_REPLY = (
    "Tell me what to drop: a to-do number from /todos (/drop 3), or a reminder or job from "
    "/reminders or /schedules (/drop s4)."
)
TODO_DONE_REPLY = "Nice work, marked done #{number}: {title}."
TODO_DROPPED_REPLY = "Dropped #{number}: {title}."
SCHEDULE_STOPPED_REPLY = "Stopped s{number}: {title}. It won't fire again."
TODO_NOT_FOUND_REPLY = "I couldn't find an open to-do #{number}."
NOTHING_TO_DROP_REPLY = "I couldn't find anything open as {item}."
# Schedules are written "s4", so their numbers never mix up with to-do numbers.
SCHEDULE_PREFIX = "s"
REMINDER_KINDS = {ScheduleKind.REMINDER}
JOB_KINDS = {
    ScheduleKind.ACTION,
    ScheduleKind.BRIEF,
    ScheduleKind.WRAPUP,
    ScheduleKind.GOAL,
    ScheduleKind.TRIGGER,
}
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
ALWAYS_ANSWER = "always"
REJECT_ANSWER = "no"
APPROVAL_BUTTON_PATTERN = (
    rf"^{APPROVAL_BUTTON_PREFIX}:\d+:({APPROVE_ANSWER}|{ALWAYS_ANSWER}|{REJECT_ANSWER})$"
)
APPROVAL_PROMPT = "🔐 Grove wants to:\n{summary}\n\nApprove?"
APPROVED_LABEL = "✅ Approved"
ALWAYS_LABEL = "✅ Approved, and this kind of action won't ask again (undo in Settings)"
REJECTED_LABEL = "❌ Rejected"
DECISION_LABELS = {
    APPROVE_ANSWER: APPROVED_LABEL,
    ALWAYS_ANSWER: ALWAYS_LABEL,
    REJECT_ANSWER: REJECTED_LABEL,
}
# Vote buttons look like "vote:12:up" (12 is the message in Grove's own database).
VOTE_BUTTON_PREFIX = "vote"
VOTE_BUTTON_PATTERN = rf"^{VOTE_BUTTON_PREFIX}:\d+:({Vote.UP}|{Vote.DOWN})$"
VOTE_LABELS = {Vote.UP: "👍", Vote.DOWN: "👎"}
VOTE_SAVED_REPLY = "Thanks, noted."
# Quiet buttons look like "quiet:12:on".
QUIET_BUTTON_PREFIX = "quiet"
QUIET_BUTTON_PATTERN = rf"^{QUIET_BUTTON_PREFIX}:\d+:(on|off)$"
QUIET_LABEL = "🔕 Quiet this topic"
UNQUIET_LABEL = "🔕 Quiet · tap to undo"
QUIET_REPLY = "Okay, I won't bring this up again."
UNQUIET_REPLY = "Okay, I may bring this up again."
VOTE_NOT_SAVED_REPLY = "That reply was deleted."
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


def approval_buttons(request: ApprovalRequest) -> InlineKeyboardMarkup:
    """The ✅ Approve and ❌ Reject buttons, and ♾️ Always allow where it has an effect."""
    button_data = f"{APPROVAL_BUTTON_PREFIX}:{request.approval_id}"
    rows = [
        [
            InlineKeyboardButton("✅ Approve", callback_data=f"{button_data}:{APPROVE_ANSWER}"),
            InlineKeyboardButton("❌ Reject", callback_data=f"{button_data}:{REJECT_ANSWER}"),
        ]
    ]
    if request.can_always_allow:
        always = f"{button_data}:{ALWAYS_ANSWER}"
        rows.append([InlineKeyboardButton("♾️ Always allow", callback_data=always)])
    return InlineKeyboardMarkup(rows)


def check_in_buttons(message_id: int, quiet: bool = False) -> InlineKeyboardMarkup:
    """👍 and 👎 for a check-in, and a button that silences its topic (or allows it again)."""
    [votes] = vote_buttons(message_id).inline_keyboard
    data = f"{QUIET_BUTTON_PREFIX}:{message_id}:{'off' if quiet else 'on'}"
    label = UNQUIET_LABEL if quiet else QUIET_LABEL
    return InlineKeyboardMarkup([votes, [InlineKeyboardButton(label, callback_data=data)]])


def button_rows(query: CallbackQuery) -> Sequence[Sequence[InlineKeyboardButton]]:
    """The buttons under the tapped message; empty when it is too old for Telegram to say."""
    markup = getattr(query.message, "reply_markup", None)
    return markup.inline_keyboard if markup is not None else ()


def vote_buttons(message_id: int | None, chosen: Vote | None = None) -> InlineKeyboardMarkup | None:
    """👍 and 👎 for a saved reply, with a tick on the chosen one."""
    if message_id is None:
        return None
    buttons = [
        InlineKeyboardButton(
            f"{label} ✓" if vote == chosen else label,
            callback_data=f"{VOTE_BUTTON_PREFIX}:{message_id}:{vote}",
        )
        for vote, label in VOTE_LABELS.items()
    ]
    return InlineKeyboardMarkup([buttons])


def pieces_with_buttons(
    reply: ChatReply, empty_text: str = ""
) -> list[tuple[str, InlineKeyboardMarkup | None]]:
    """The reply's text in pieces Telegram accepts; the last one carries the vote buttons."""
    pieces = split_message(reply.text or empty_text, TELEGRAM_PIECE_LENGTH)
    last = len(pieces) - 1
    return [
        (piece, vote_buttons(reply.message_id) if index == last else None)
        for index, piece in enumerate(pieces)
    ]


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

    async def send_alert(self, text: str) -> None:
        """Send a warning; if Telegram can't be reached, log it instead of failing the caller."""
        try:
            await self.send(text)
        except TelegramError as error:
            logger.error("telegram_alert_failed", error=repr(error))

    async def send_check_in(self, reply: ChatReply) -> None:
        """Send something Grove noticed; if Telegram can't be reached, only log it."""
        try:
            async with self._bot:
                await self._send_piece(reply.text, check_in_buttons(reply.message_id))
        except TelegramError as error:
            logger.error("telegram_check_in_failed", error=repr(error))

    async def send_reply(self, reply: ChatReply) -> None:
        """Send a whole Grove reply: its text, pictures, and Approve/Reject prompts.

        A button pressed here is handled by the bot in the server process, which continues
        the run from its saved checkpoint.
        """
        async with self._bot:
            for piece, buttons in pieces_with_buttons(reply):
                await self._send_piece(piece, buttons)
            for attachment in reply.attachments:
                await self._bot.send_photo(
                    self._owner_id, attachment.image, caption=attachment.caption
                )
            for request in reply.approvals:
                await self._send_approval_request(request)

    async def _send_approval_request(self, request: ApprovalRequest) -> None:
        """Ask the owner to approve one action, with a preview picture if there is one."""
        prompt = APPROVAL_PROMPT.format(summary=request.summary)
        buttons = approval_buttons(request)
        if request.preview is None:
            await self._bot.send_message(self._owner_id, prompt, reply_markup=buttons)
            return
        await self._bot.send_photo(
            self._owner_id, request.preview, caption=prompt, reply_markup=buttons
        )

    async def _send_piece(self, piece: str, buttons: InlineKeyboardMarkup | None = None) -> None:
        """Send one piece, as formatted HTML if Telegram accepts it."""
        try:
            await self._bot.send_message(
                self._owner_id,
                markdown_to_telegram_html(piece),
                parse_mode=ParseMode.HTML,
                reply_markup=buttons,
            )
        except BadRequest:
            logger.warning("telegram_formatting_rejected")
            await self._bot.send_message(self._owner_id, piece, reply_markup=buttons)


class TelegramBot:
    """Receives the owner's Telegram messages and answers them through ChatService."""

    def __init__(
        self,
        token: str,
        owner_id: int | None,
        chat_service: ChatService,
        memory_service: MemoryService,
        todo_service: TodoService,
        schedule_service: ScheduleService,
        browser_client: BrowserClient | None = None,
        viewer_url: str = "",
    ) -> None:
        """Set up the bot and its handlers. Nothing connects to Telegram until `start()`."""
        self._owner_id = owner_id
        self._chat_service = chat_service
        self._memory_service = memory_service
        self._todo_service = todo_service
        self._schedule_service = schedule_service
        self._browser_client = browser_client
        self._viewer_url = viewer_url
        self._application = Application.builder().token(token).build()
        self._application.add_handler(CommandHandler("start", self.handle_start))
        self._application.add_handler(CommandHandler("new", self.handle_new))
        self._application.add_handler(CommandHandler("setup", self.handle_setup))
        self._application.add_handler(CommandHandler("memory", self.handle_memory))
        self._application.add_handler(CommandHandler("forget", self.handle_forget))
        self._application.add_handler(CommandHandler(["todos", "tasks"], self.handle_todos))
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
        self._application.add_handler(
            CallbackQueryHandler(self.handle_vote_button, pattern=VOTE_BUTTON_PATTERN)
        )
        self._application.add_handler(
            CallbackQueryHandler(self.handle_quiet_button, pattern=QUIET_BUTTON_PATTERN)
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

    async def handle_setup(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Start the setup interview in a fresh conversation."""
        if await self._reject_if_not_owner(update):
            return
        await update.effective_chat.send_chat_action(ChatAction.TYPING)
        conversation_id = await self._chat_service.start_new_conversation(Channel.TELEGRAM)
        reply = await self._chat_service.reply(conversation_id, SETUP_REQUEST)
        await self._send_reply(update.message, reply)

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

    async def handle_todos(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the owner's open to-dos (also answers /tasks)."""
        if await self._reject_if_not_owner(update):
            return
        owner_id = await self._chat_service.get_owner_id()
        todos = await self._todo_service.open_todos(owner_id)
        if not todos:
            await update.message.reply_text(NO_OPEN_TODOS_REPLY)
            return
        clock = self._todo_service.clock
        lines = ["📝 Your to-dos:"] + [format_todo(todo, clock) for todo in todos]
        lines.append("Use /done <number> when one is finished, or /drop <number> to remove it.")
        await self._send_lines(update, lines)

    async def handle_reminders(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the active reminders, soonest first."""
        await self._list_schedules(update, REMINDER_KINDS, "⏰ Reminders:", NO_REMINDERS_REPLY)

    async def handle_schedules(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """List the jobs Grove will do itself (and the morning brief), soonest first."""
        await self._list_schedules(update, JOB_KINDS, "🤖 Scheduled jobs:", NO_SCHEDULES_REPLY)

    async def _list_schedules(
        self, update: Update, kinds: set[ScheduleKind], heading: str, empty_reply: str
    ) -> None:
        """Send the active schedules of the given kinds."""
        if await self._reject_if_not_owner(update):
            return
        owner_id = await self._chat_service.get_owner_id()
        schedules = await self._schedule_service.active(owner_id, include_paused=True)
        chosen = [schedule for schedule in schedules if schedule.kind in kinds]
        if not chosen:
            await update.message.reply_text(empty_reply)
            return
        clock = self._schedule_service.clock
        lines = [heading] + [format_schedule(schedule, clock) for schedule in chosen]
        lines.append("Use /drop s<number> to stop one, e.g. /drop s4.")
        await self._send_lines(update, lines)

    async def _send_lines(self, update: Update, lines: list[str]) -> None:
        """Send a list as one message, split if it is too long for Telegram."""
        for piece in split_message("\n".join(lines)):
            await update.message.reply_text(piece)

    async def handle_done(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Mark a to-do done by its number."""
        if await self._reject_if_not_owner(update):
            return
        argument = " ".join(context.args or []).strip().lstrip("#")
        if not argument.isdigit():
            await update.message.reply_text(DONE_USAGE_REPLY)
            return
        owner_id = await self._chat_service.get_owner_id()
        todo = await self._todo_service.complete(owner_id, int(argument))
        if todo is None:
            await update.message.reply_text(TODO_NOT_FOUND_REPLY.format(number=argument))
            return
        await update.message.reply_text(TODO_DONE_REPLY.format(number=todo.id, title=todo.title))

    async def handle_drop(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Drop a to-do (/drop 12) or stop a reminder or job (/drop s4)."""
        if await self._reject_if_not_owner(update):
            return
        argument = " ".join(context.args or []).strip().lstrip("#").lower()
        is_schedule = argument.startswith(SCHEDULE_PREFIX)
        number = argument.removeprefix(SCHEDULE_PREFIX)
        if not number.isdigit():
            await update.message.reply_text(DROP_USAGE_REPLY)
            return
        owner_id = await self._chat_service.get_owner_id()
        if is_schedule:
            reply = await self._stop_schedule(owner_id, int(number))
        else:
            reply = await self._drop_todo(owner_id, int(number))
        await update.message.reply_text(reply)

    async def _stop_schedule(self, owner_id: int, number: int) -> str:
        """Cancel a reminder or job and say what happened."""
        schedule = await self._schedule_service.cancel(owner_id, number)
        if schedule is None:
            return NOTHING_TO_DROP_REPLY.format(item=f"{SCHEDULE_PREFIX}{number}")
        return SCHEDULE_STOPPED_REPLY.format(number=number, title=schedule.title)

    async def _drop_todo(self, owner_id: int, number: int) -> str:
        """Drop a to-do and say what happened."""
        todo = await self._todo_service.drop(owner_id, number)
        if todo is None:
            return NOTHING_TO_DROP_REPLY.format(item=number)
        return TODO_DROPPED_REPLY.format(number=number, title=todo.title)

    async def handle_message(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Answer a text message from the owner."""
        if await self._reject_if_not_owner(update):
            return
        await update.effective_chat.send_chat_action(ChatAction.TYPING)
        conversation_id = await self._chat_service.continue_latest_conversation(Channel.TELEGRAM)
        reply = await self._chat_service.reply(conversation_id, update.message.text)
        await self._send_reply(update.message, reply)

    async def handle_approval_button(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Record the owner's ✅, ♾️ or ❌ on an action, then continue Grove's reply."""
        query = update.callback_query
        if await self._reject_tap_if_not_owner(query):
            return
        # Stops the button's loading spinner straight away.
        await query.answer()
        _, approval_id, answer = query.data.split(":")
        try:
            approval = await self._chat_service.decide(
                int(approval_id), approved=answer != REJECT_ANSWER, always=answer == ALWAYS_ANSWER
            )
        except ApprovalNotPendingError as error:
            old_text = query.message.caption if query.message.photo else query.message.text
            await self._replace_prompt(query, f"{old_text}\n\n{error}")
            return
        outcome = DECISION_LABELS[answer]
        # The buttons are removed, so the message shows what was decided.
        await self._replace_prompt(
            query, DECIDED_TEMPLATE.format(summary=approval.summary, outcome=outcome)
        )
        await query.message.chat.send_action(ChatAction.TYPING)
        await self._send_reply(query.message, await self._chat_service.continue_after(approval))

    async def handle_vote_button(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Save the owner's 👍 or 👎 on a reply and tick the button."""
        query = update.callback_query
        if await self._reject_tap_if_not_owner(query):
            return
        _, message_id, answer = query.data.split(":")
        vote = Vote(answer)
        saved = await self._chat_service.save_vote(int(message_id), vote)
        await query.answer(VOTE_SAVED_REPLY if saved else VOTE_NOT_SAVED_REPLY)
        if not saved:
            return
        [votes] = vote_buttons(int(message_id), vote).inline_keyboard
        # A check-in has a second row with its quiet button, which must stay.
        await self._replace_buttons(query, [votes, *button_rows(query)[1:]])

    async def handle_quiet_button(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Silence a check-in's topic, or allow it again."""
        query = update.callback_query
        if await self._reject_tap_if_not_owner(query):
            return
        _, message_id, answer = query.data.split(":")
        quiet = answer == "on"
        if not await self._chat_service.set_quiet(int(message_id), quiet):
            await query.answer(VOTE_NOT_SAVED_REPLY)
            return
        await query.answer(QUIET_REPLY if quiet else UNQUIET_REPLY)
        [votes, quiet_row] = check_in_buttons(int(message_id), quiet).inline_keyboard
        shown = button_rows(query)
        await self._replace_buttons(query, [shown[0] if shown else votes, quiet_row])

    async def _replace_buttons(
        self, query: CallbackQuery, rows: Sequence[Sequence[InlineKeyboardButton]]
    ) -> None:
        """Show new buttons under a message."""
        try:
            await query.edit_message_reply_markup(InlineKeyboardMarkup(rows))
        except BadRequest:
            # The same button was tapped twice: Telegram refuses an edit that changes nothing.
            logger.info("telegram_buttons_unchanged")

    async def _reject_tap_if_not_owner(self, query: CallbackQuery) -> bool:
        """Answer a button tap by anyone else, and return True if it was rejected."""
        if query.from_user.id == self._owner_id:
            return False
        logger.warning("telegram_tap_from_stranger", user_id=query.from_user.id)
        await query.answer(PRIVATE_BOT_REPLY)
        return True

    async def _replace_prompt(self, query: CallbackQuery, text: str) -> None:
        """Replace an approval prompt's words (and drop its buttons); photos have a caption."""
        if query.message.photo:
            await query.edit_message_caption(caption=text)
            return
        await query.edit_message_text(text)

    async def _send_reply(self, message: Message, reply: ChatReply) -> None:
        """Send Grove's text, then one Approve/Reject prompt per action it wants to take."""
        if reply.text or not (reply.approvals or reply.attachments):
            for piece, buttons in pieces_with_buttons(reply, EMPTY_REPLY):
                await self._send_formatted(message, piece, buttons)
        for attachment in reply.attachments:
            await message.reply_photo(attachment.image, caption=attachment.caption)
        for request in reply.approvals:
            await self._send_approval_request(message, request)

    async def _send_approval_request(self, message: Message, request: ApprovalRequest) -> None:
        """Ask the owner to approve one action, with ✅ and ❌ buttons."""
        buttons = approval_buttons(request)
        prompt = APPROVAL_PROMPT.format(summary=request.summary)
        if request.preview is None:
            await message.reply_text(prompt, reply_markup=buttons)
            return
        # The screenshot shows exactly what will be clicked or typed into, marked in red.
        await message.reply_photo(request.preview, caption=prompt, reply_markup=buttons)

    async def _send_formatted(
        self, message: Message, text: str, buttons: InlineKeyboardMarkup | None
    ) -> None:
        """Send text with bold, code, and bullets shown properly; plain text if that fails."""
        try:
            await message.reply_text(
                markdown_to_telegram_html(text), parse_mode=ParseMode.HTML, reply_markup=buttons
            )
        except BadRequest:
            # Telegram rejects badly nested formatting; the words matter more than the bold.
            logger.warning("telegram_formatting_rejected")
            await message.reply_text(text, reply_markup=buttons)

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
