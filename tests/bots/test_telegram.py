"""Tests for the Telegram bot, using fake Telegram updates and a fake chat service."""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.constants import ParseMode
from telegram.error import BadRequest

from grove.agent.approvals import ApprovalNotPendingError
from grove.api.chat import ApprovalRequest, ChatReply
from grove.bots.telegram import (
    FORGET_USAGE_REPLY,
    NEW_CONVERSATION_REPLY,
    NO_OPEN_TODOS_REPLY,
    NO_REMINDERS_REPLY,
    NO_SCHEDULES_REPLY,
    PRIVATE_BOT_REPLY,
    TELEGRAM_PIECE_LENGTH,
    TelegramBot,
    check_in_buttons,
    markdown_to_telegram_html,
    split_message,
)
from grove.core.database import Channel, Schedule, ScheduleKind, Todo, Vote
from grove.memory.preferences import SETUP_REQUEST, Preference, PreferenceProfile
from grove.tools.registry import Attachment
from tests.fakes import TEST_CLOCK, TEST_NOW

OWNER_ID = 1001
STRANGER_ID = 2002
# Telegram checks only the token's shape until the bot connects, so a fake one works offline.
FAKE_TOKEN = "123456:fake-token-for-tests"


class FakeChatService:
    """Stands in for ChatService and records what the bot asked it to do."""

    def __init__(self, reply: str = "Hello from Grove") -> None:
        """Answer every message with the given reply."""
        self.reply_text = reply
        self.approvals: list[ApprovalRequest] = []
        self.decisions: list[tuple[int, ...]] = []
        self.decide_error: Exception | None = None
        self.received_messages: list[str] = []
        self.votes: list[tuple[int, Vote]] = []
        self.quiet: list[tuple[int, bool]] = []
        self.new_conversation_channels: list[Channel] = []

    async def continue_latest_conversation(self, channel: Channel) -> int:
        """Pretend conversation 1 is the latest one."""
        return 1

    async def start_new_conversation(self, channel: Channel) -> int:
        """Record that a new conversation was started."""
        self.new_conversation_channels.append(channel)
        return 2

    async def reply(self, conversation_id: int, user_message: str) -> ChatReply:
        """Record the message and return the fixed reply."""
        self.received_messages.append(user_message)
        return ChatReply(text=self.reply_text, message_id=12, approvals=self.approvals)

    async def save_vote(self, message_id: int, vote: Vote) -> bool:
        """Record the vote."""
        self.votes.append((message_id, vote))
        return True

    async def set_quiet(self, message_id: int, quiet: bool) -> bool:
        """Record the choice."""
        self.quiet.append((message_id, quiet))
        return True

    async def get_owner_id(self) -> int:
        """Pretend the owner is user 1."""
        return 1

    async def decide(
        self, approval_id: int, approved: bool, always: bool = False
    ) -> SimpleNamespace:
        """Record the decision, or fail like an already-decided request."""
        if self.decide_error is not None:
            raise self.decide_error
        decision = (approval_id, approved, always) if always else (approval_id, approved)
        self.decisions.append(decision)
        return SimpleNamespace(summary="Save a note: buy milk", approved=approved)

    async def continue_after(self, approval: SimpleNamespace) -> ChatReply:
        """Return the rest of the reply after a decision."""
        return ChatReply(text="Saved it.", approvals=[])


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
        self.profile = PreferenceProfile(
            about_me="- Call me: boss", current=[Preference(key="drink", value="tea")]
        )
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


class FakeTodoService:
    """Stands in for TodoService with two open to-dos."""

    def __init__(self) -> None:
        """Start with two open to-dos."""
        self.todos = [
            Todo(
                id=3,
                title="Finish the demo site",
                due_text="by Friday",
                due_on=date(2026, 11, 13),
            ),
            Todo(id=4, title="Book train to Mohali"),
        ]
        self.clock = TEST_CLOCK
        self.completed: list[int] = []
        self.dropped: list[int] = []

    async def open_todos(self, user_id: int) -> list[Todo]:
        """Return the open to-dos."""
        return self.todos

    async def complete(self, user_id: int, todo_id: int) -> Todo | None:
        """Record a completion if the to-do is open."""
        return self._close(todo_id, self.completed)

    async def drop(self, user_id: int, todo_id: int) -> Todo | None:
        """Record a drop if the to-do is open."""
        return self._close(todo_id, self.dropped)

    def _close(self, todo_id: int, closed_ids: list[int]) -> Todo | None:
        """Move an open to-do into the given list."""
        found = [todo for todo in self.todos if todo.id == todo_id]
        if not found:
            return None
        self.todos = [todo for todo in self.todos if todo.id != todo_id]
        closed_ids.append(todo_id)
        return found[0]


class FakeScheduleService:
    """Stands in for ScheduleService with a reminder, the morning brief, and a job."""

    def __init__(self) -> None:
        """Start with three active schedules, soonest first."""
        self.schedules = [
            Schedule(
                id=5,
                kind=ScheduleKind.REMINDER,
                title="Go to the gym",
                next_run_at=TEST_NOW + timedelta(hours=10),
            ),
            Schedule(
                id=7,
                kind=ScheduleKind.BRIEF,
                title="Morning brief",
                repeat="daily",
                next_run_at=TEST_NOW + timedelta(hours=11),
            ),
            Schedule(
                id=6,
                kind=ScheduleKind.ACTION,
                title="Joke",
                instruction="Tell the owner a fresh joke.",
                next_run_at=TEST_NOW + timedelta(hours=20, minutes=19),
            ),
        ]
        self.clock = TEST_CLOCK
        self.cancelled: list[int] = []

    async def active(self, user_id: int, include_paused: bool = False) -> list[Schedule]:
        """Return the active schedules."""
        return self.schedules

    async def cancel(self, user_id: int, schedule_id: int) -> Schedule | None:
        """Record a cancellation if the schedule is active."""
        found = [schedule for schedule in self.schedules if schedule.id == schedule_id]
        if not found:
            return None
        self.schedules = [schedule for schedule in self.schedules if schedule.id != schedule_id]
        self.cancelled.append(schedule_id)
        return found[0]


def make_bot(
    chat_service: FakeChatService,
    owner_id: int | None = OWNER_ID,
    memory_service: FakeMemoryService | None = None,
    todo_service: FakeTodoService | None = None,
    schedule_service: FakeScheduleService | None = None,
) -> TelegramBot:
    """A bot wired to the fake services."""
    return TelegramBot(
        FAKE_TOKEN,
        owner_id,
        chat_service,
        memory_service or FakeMemoryService(),
        todo_service or FakeTodoService(),
        schedule_service or FakeScheduleService(),
    )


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
    assert "About you (you wrote this in user.md):\n- Call me: boss" in overview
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


async def test_todos_command_lists_open_to_dos() -> None:
    """/todos (and /tasks) shows each open to-do with its number and due date."""
    update = make_update(OWNER_ID, "/todos")

    await make_bot(FakeChatService()).handle_todos(update, None)

    listing = sent_replies(update)[0]
    assert "#3 Finish the demo site (due: by Friday = Fri 13 Nov)" in listing
    assert "#4 Book train to Mohali" in listing


async def test_reminders_command_lists_only_reminders() -> None:
    """/reminders shows reminders with their exact time; jobs are not listed there."""
    update = make_update(OWNER_ID, "/reminders")

    await make_bot(FakeChatService()).handle_reminders(update, None)

    assert sent_replies(update) == [
        "⏰ Reminders:\n"
        "#s5 Fri 13 Nov, 07:00 AM: Go to the gym\n"
        "Use /drop s<number> to stop one, e.g. /drop s4."
    ]


async def test_schedules_command_lists_jobs_and_the_brief() -> None:
    """/schedules shows Grove's jobs and the repeating morning brief."""
    update = make_update(OWNER_ID, "/schedules")

    await make_bot(FakeChatService()).handle_schedules(update, None)

    assert sent_replies(update) == [
        "🤖 Scheduled jobs:\n"
        "#s7 Fri 13 Nov, 08:00 AM 🔁 every day: Morning brief\n"
        "#s6 Fri 13 Nov, 05:19 PM: Tell the owner a fresh joke.\n"
        "Use /drop s<number> to stop one, e.g. /drop s4."
    ]


async def test_empty_lists_say_how_to_add_one() -> None:
    """With nothing set, each command explains how to set one."""
    todo_service = FakeTodoService()
    todo_service.todos = []
    schedule_service = FakeScheduleService()
    schedule_service.schedules = []
    bot = make_bot(FakeChatService(), todo_service=todo_service, schedule_service=schedule_service)
    updates = [make_update(OWNER_ID, command) for command in ["/todos", "/reminders", "/schedules"]]

    await bot.handle_todos(updates[0], None)
    await bot.handle_reminders(updates[1], None)
    await bot.handle_schedules(updates[2], None)

    assert [sent_replies(update) for update in updates] == [
        [NO_OPEN_TODOS_REPLY],
        [NO_REMINDERS_REPLY],
        [NO_SCHEDULES_REPLY],
    ]


async def test_done_marks_a_to_do_finished() -> None:
    """/done 3 completes to-do #3 and names it."""
    todo_service = FakeTodoService()
    update = make_update(OWNER_ID, "/done 3")

    await make_bot(FakeChatService(), todo_service=todo_service).handle_done(update, with_args("3"))

    assert todo_service.completed == [3]
    assert sent_replies(update) == ["Nice work, marked done #3: Finish the demo site."]


async def test_drop_a_to_do_or_a_schedule() -> None:
    """/drop #4 drops to-do #4; /drop s6 stops schedule 6. The numbers never mix up."""
    todo_service = FakeTodoService()
    schedule_service = FakeScheduleService()
    bot = make_bot(FakeChatService(), todo_service=todo_service, schedule_service=schedule_service)
    drop_todo = make_update(OWNER_ID, "/drop #4")
    stop_schedule = make_update(OWNER_ID, "/drop s6")

    await bot.handle_drop(drop_todo, with_args("#4"))
    await bot.handle_drop(stop_schedule, with_args("s6"))

    assert (todo_service.dropped, schedule_service.cancelled) == ([4], [6])
    assert sent_replies(drop_todo) == ["Dropped #4: Book train to Mohali."]
    assert sent_replies(stop_schedule) == ["Stopped s6: Joke. It won't fire again."]


async def test_unknown_or_missing_numbers() -> None:
    """A wrong number is reported, and a missing one gets usage help."""
    unknown = make_update(OWNER_ID, "/done 99")
    missing = make_update(OWNER_ID, "/done")
    unknown_schedule = make_update(OWNER_ID, "/drop s99")
    bot = make_bot(FakeChatService())

    await bot.handle_done(unknown, with_args("99"))
    await bot.handle_done(missing, with_args())
    await bot.handle_drop(unknown_schedule, with_args("s99"))

    assert sent_replies(unknown) == ["I couldn't find an open to-do #99."]
    assert "/done 3" in sent_replies(missing)[0]
    assert sent_replies(unknown_schedule) == ["I couldn't find anything open as s99."]


# --- approvals -----------------------------------------------------------------------------


def make_button_tap(user_id: int, data: str, with_photo: bool = False) -> SimpleNamespace:
    """A fake Telegram update for a tap on an inline button (under a text or a photo)."""
    prompt = "🔐 Grove wants to:\nSave a note: buy milk\n\nApprove?"
    message = SimpleNamespace(
        text=None if with_photo else prompt,
        caption=prompt if with_photo else None,
        photo=["a photo"] if with_photo else [],
        reply_text=AsyncMock(),
        chat=SimpleNamespace(send_action=AsyncMock()),
    )
    query = SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        data=data,
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        edit_message_reply_markup=AsyncMock(),
        edit_message_caption=AsyncMock(),
        message=message,
    )
    return SimpleNamespace(callback_query=query)


async def test_actions_to_approve_come_with_buttons() -> None:
    """After the text, each pending action is sent with Approve and Reject buttons."""
    chat_service = FakeChatService(reply="On it.")
    chat_service.approvals = [ApprovalRequest(approval_id=5, summary="Save a note: buy milk")]
    update = make_update(OWNER_ID, "note: buy milk")

    await make_bot(chat_service).handle_message(update, None)

    first_call, prompt_call = update.message.reply_text.call_args_list
    assert "On it." in first_call.args[0]
    assert prompt_call.args[0] == "🔐 Grove wants to:\nSave a note: buy milk\n\nApprove?"
    [[approve, reject], [always]] = prompt_call.kwargs["reply_markup"].inline_keyboard
    assert (approve.callback_data, reject.callback_data) == ("approval:5:yes", "approval:5:no")
    assert always.callback_data == "approval:5:always"


async def test_owner_tap_records_the_decision_and_continues() -> None:
    """Approve is recorded, the buttons are replaced by the outcome, and the reply goes on."""
    chat_service = FakeChatService()
    tap = make_button_tap(OWNER_ID, "approval:5:yes")

    await make_bot(chat_service).handle_approval_button(tap, None)

    assert chat_service.decisions == [(5, True)]
    tap.callback_query.edit_message_text.assert_awaited_once_with(
        "🔐 Save a note: buy milk\n\n✅ Approved"
    )
    assert "Saved it." in tap.callback_query.message.reply_text.call_args.args[0]


async def test_a_long_reply_has_vote_buttons_once_and_a_tap_is_saved() -> None:
    """Only the last piece has 👍/👎; a tap saves the vote and ticks it, even when repeated."""
    chat_service = FakeChatService(reply="word\n" * 1500)
    update = make_update(OWNER_ID)
    bot = make_bot(chat_service)
    await bot.handle_message(update, None)
    markups = [call.kwargs["reply_markup"] for call in update.message.reply_text.call_args_list]
    [[_, down]] = markups[-1].inline_keyboard
    tap = make_button_tap(OWNER_ID, down.callback_data)
    await bot.handle_vote_button(tap, None)
    tap.callback_query.edit_message_reply_markup.side_effect = BadRequest("not modified")
    await bot.handle_vote_button(tap, None)

    assert len(markups) > 1 and markups[:-1] == [None] * (len(markups) - 1)
    assert chat_service.votes == [(12, Vote.DOWN)] * 2
    [[up, down]] = tap.callback_query.edit_message_reply_markup.call_args.args[0].inline_keyboard
    assert (up.text, down.text) == ("👍", "👎 ✓")


async def test_a_topic_can_be_silenced_and_allowed_again() -> None:
    """Each tap flips the button; a vote keeps it, and the vote's tick stays too."""
    chat_service = FakeChatService()
    bot = make_bot(chat_service)
    markup = check_in_buttons(12)
    labels = []
    for handler, row in (
        (bot.handle_quiet_button, 1),
        (bot.handle_vote_button, 0),
        (bot.handle_quiet_button, 1),
    ):
        tap = make_button_tap(OWNER_ID, markup.inline_keyboard[row][0].callback_data)
        tap.callback_query.message.reply_markup = markup
        await handler(tap, None)
        markup = tap.callback_query.edit_message_reply_markup.call_args.args[0]
        labels.append([button.text for buttons in markup.inline_keyboard for button in buttons])

    assert chat_service.quiet == [(12, True), (12, False)]
    assert labels == [
        ["👍", "👎", "🔕 Quiet · tap to undo"],
        ["👍 ✓", "👎", "🔕 Quiet · tap to undo"],
        ["👍 ✓", "👎", "🔕 Quiet this topic"],
    ]


async def test_setup_command_starts_the_interview_in_a_new_chat() -> None:
    """/setup sends the fixed request, so the chat service knows the setup is on."""
    chat_service = FakeChatService(reply="What do you do for work?")
    update = make_update(OWNER_ID, "/setup")

    await make_bot(chat_service).handle_setup(update, None)

    assert chat_service.new_conversation_channels == [Channel.TELEGRAM]
    assert chat_service.received_messages == [SETUP_REQUEST]
    assert sent_replies(update) == ["What do you do for work?"]


async def test_strangers_cannot_vote_or_silence() -> None:
    """Someone else's tap saves nothing."""
    chat_service = FakeChatService()
    await make_bot(chat_service).handle_quiet_button(
        make_button_tap(STRANGER_ID, "quiet:12:on"), None
    )
    await make_bot(chat_service).handle_vote_button(
        make_button_tap(STRANGER_ID, "vote:12:up"), None
    )

    assert chat_service.votes == [] and chat_service.quiet == []


async def test_always_allow_tap_approves_and_says_it_will_not_ask_again() -> None:
    """Always allow approves this action and remembers the choice, and the prompt says so."""
    chat_service = FakeChatService()
    tap = make_button_tap(OWNER_ID, "approval:5:always")

    await make_bot(chat_service).handle_approval_button(tap, None)

    assert chat_service.decisions == [(5, True, True)]
    edited_text = tap.callback_query.edit_message_text.call_args.args[0]
    assert "won't ask again" in edited_text


async def test_strangers_cannot_approve() -> None:
    """A tap from anyone but the owner is refused and changes nothing."""
    chat_service = FakeChatService()
    tap = make_button_tap(STRANGER_ID, "approval:5:yes")

    await make_bot(chat_service).handle_approval_button(tap, None)

    assert chat_service.decisions == []
    tap.callback_query.answer.assert_awaited_once_with(PRIVATE_BOT_REPLY)
    tap.callback_query.edit_message_text.assert_not_awaited()


async def test_a_second_tap_explains_it_was_already_decided() -> None:
    """Tapping again after a decision shows why nothing happened, instead of running it twice."""
    chat_service = FakeChatService()
    chat_service.decide_error = ApprovalNotPendingError("This request was already approved.")
    tap = make_button_tap(OWNER_ID, "approval:5:yes")

    await make_bot(chat_service).handle_approval_button(tap, None)

    edited_text = tap.callback_query.edit_message_text.call_args.args[0]
    assert edited_text.endswith("This request was already approved.")
    tap.callback_query.message.reply_text.assert_not_awaited()


async def test_actions_with_a_screenshot_are_sent_as_a_photo() -> None:
    """A browser action's approval comes as the marked screenshot, captioned, with buttons."""
    chat_service = FakeChatService(reply="")
    chat_service.approvals = [
        ApprovalRequest(approval_id=6, summary='Click "Add to Cart"', preview=b"png-bytes")
    ]
    update = make_update(OWNER_ID, "add it to cart")
    update.message.reply_photo = AsyncMock()

    await make_bot(chat_service).handle_message(update, None)

    update.message.reply_text.assert_not_awaited()
    photo_call = update.message.reply_photo.call_args
    assert photo_call.args[0] == b"png-bytes"
    assert photo_call.kwargs["caption"] == '🔐 Grove wants to:\nClick "Add to Cart"\n\nApprove?'
    assert photo_call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "approval:6:yes"


async def test_deciding_on_a_photo_prompt_updates_its_caption() -> None:
    """Photos have captions, not text, so the caption is what shows the decision."""
    tap = make_button_tap(OWNER_ID, "approval:6:no", with_photo=True)

    await make_bot(FakeChatService()).handle_approval_button(tap, None)

    tap.callback_query.edit_message_caption.assert_awaited_once_with(
        caption="🔐 Save a note: buy milk\n\n❌ Rejected"
    )
    tap.callback_query.edit_message_text.assert_not_awaited()


class FakeBrowserClient:
    """Stands in for BrowserClient and records which pages were shown to the owner."""

    def __init__(self, sites: list[str]) -> None:
        """Allow the given sites."""
        self.signed_in_sites = sites
        self.shown: list[str] = []

    async def show_to_owner(self, url: str) -> None:
        """Record the page instead of opening a browser."""
        self.shown.append(url)


async def test_signin_opens_the_site_and_explains_the_viewer() -> None:
    """/signin opens the first allowed site and points the owner to the viewer."""
    browser = FakeBrowserClient(["amazon.in"])
    bot = TelegramBot(
        FAKE_TOKEN,
        OWNER_ID,
        FakeChatService(),
        FakeMemoryService(),
        FakeTodoService(),
        FakeScheduleService(),
        browser,
        "http://localhost:6080",
    )
    update = make_update(OWNER_ID, "/signin")

    await bot.handle_signin(update, with_args())

    assert browser.shown == ["https://www.amazon.in/"]
    assert "open http://localhost:6080" in sent_replies(update)[0]


async def test_signin_refuses_sites_not_in_the_list() -> None:
    """Only sites in LOGGED_IN_SITES can be signed in to."""
    browser = FakeBrowserClient(["amazon.in"])
    bot = TelegramBot(
        FAKE_TOKEN,
        OWNER_ID,
        FakeChatService(),
        FakeMemoryService(),
        FakeTodoService(),
        FakeScheduleService(),
        browser,
    )
    update = make_update(OWNER_ID, "/signin flipkart.com")

    await bot.handle_signin(update, with_args("flipkart.com"))

    assert browser.shown == []
    assert sent_replies(update) == ["flipkart.com is not in LOGGED_IN_SITES (amazon.in)."]


async def test_pictures_from_tools_are_sent_as_photos() -> None:
    """A screenshot Grove took comes right after its text, as a captioned photo."""
    chat_service = FakeChatService(reply="Here it is.")
    update = make_update(OWNER_ID, "send me a screenshot")
    update.message.reply_photo = AsyncMock()

    async def reply_with_picture(conversation_id: int, user_message: str) -> ChatReply:
        """Answer with text and one screenshot."""
        picture = Attachment(image=b"png-bytes", caption="📸 Amazon.in")
        return ChatReply(text="Here it is.", attachments=[picture])

    chat_service.reply = reply_with_picture
    await make_bot(chat_service).handle_message(update, None)

    assert "Here it is." in sent_replies(update)[0]
    update.message.reply_photo.assert_awaited_once_with(b"png-bytes", caption="📸 Amazon.in")
