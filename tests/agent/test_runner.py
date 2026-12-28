"""Tests for the agent loop, with a scripted fake model so every step is predictable."""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
import structlog
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.approvals import AlwaysAllowedFile
from grove.agent.runner import (
    CHECK_PROMISE,
    MAX_AGENT_STEPS,
    REPEATED_CALL_FEEDBACK,
    STEP_LIMIT_REPLY,
    AgentRunner,
    ends_with_a_promise,
    next_step,
    open_checkpointer,
    with_doc_guide,
)
from grove.api.app import build_tool_registry
from grove.api.chat import format_actions_section
from grove.core.database import AuditLogEntry, MessageRole, ToolAccess, ToolCallStatus
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ChatTurn, ModelRouter
from grove.tools.builtin.basic import build_basic_tools
from grove.tools.registry import Tool, ToolOutbox, ToolRegistry
from grove.tools.selection import DOC_GUIDE
from tests.fakes import TEST_CLOCK, ScriptedChatModel, make_test_settings, tool_call

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "OPENAI_API_KEY": "fake-openai-key"}
QUESTION = [ChatTurn(role=MessageRole.USER, content="What time is it?")]
TEST_TIME = "Thursday, 2026-11-12, 09:00 PM IST"


def make_router(model: ScriptedChatModel, monkeypatch: pytest.MonkeyPatch) -> ModelRouter:
    """A router whose chat model is the given scripted fake."""
    monkeypatch.setattr(router_module, "init_chat_model", lambda *_, **__: model)
    chat_choice = ModelChoice(provider="groq", model="fake-chat")
    models_config = ModelsConfig(
        tasks={
            TaskType.CHAT: chat_choice,
            TaskType.PLANNING: chat_choice,
            TaskType.EXTRACTION: chat_choice,
            TaskType.EMBEDDING: ModelChoice(provider="openai", model="fake-embedding"),
        }
    )
    return ModelRouter(models_config, build_default_registry(), FAKE_ENVIRONMENT)


@pytest.fixture
def tool_registry(
    database_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> ToolRegistry:
    """Grove's real tools (the time tool), logging to the test database."""
    return build_tool_registry(
        database_session_factory, TEST_CLOCK, make_test_settings(tmp_path), ToolOutbox()
    )


async def run_agent(runner: AgentRunner, run_id: str = "test-run") -> str:
    """Run the agent on the time question and return the whole reply."""
    return "".join([text async for text in runner.stream_reply(run_id, QUESTION)])


async def test_model_uses_a_tool_then_answers(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch, database_session: AsyncSession
) -> None:
    """The model asks for the time tool, gets its result as data, then answers."""
    model = ScriptedChatModel(
        replies=[tool_call("current_time", {}), AIMessage(content="It is 9 PM.")]
    )
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    reply = await run_agent(runner)

    assert reply == "It is 9 PM."
    tool_result = model.calls[1][-1]
    assert isinstance(tool_result, ToolMessage)
    assert tool_result.content == TEST_TIME
    [audit_row] = (await database_session.scalars(select(AuditLogEntry))).all()
    assert (audit_row.run_id, audit_row.tool_name) == ("test-run", "current_time")


async def test_each_run_step_is_logged_without_message_text(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run logs its start, each model call, the tool call, and a summary, but no message text."""
    model = ScriptedChatModel(
        replies=[tool_call("current_time", {}), AIMessage(content="It is 9 PM.")]
    )
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    with structlog.testing.capture_logs() as logs:
        await run_agent(runner)

    assert [log["event"] for log in logs] == [
        "agent_run_started",
        "agent_model_call",
        "tool_called",
        "agent_model_call",
        "agent_run_finished",
    ]
    assert logs[1]["tools_requested"] == ["current_time"]
    summary = logs[-1]
    assert (summary["model_calls"], summary["tool_calls"], summary["reply_chars"]) == (2, 1, 11)
    assert all(log["run_id"] == "test-run" for log in logs)
    assert "What time is it?" not in str(logs)


async def test_plain_answer_needs_one_model_call(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without tool calls the loop ends after the first answer."""
    model = ScriptedChatModel(replies=[AIMessage(content="Hi there!")])
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    assert await run_agent(runner) == "Hi there!"
    assert len(model.calls) == 1


async def test_text_before_and_after_a_tool_is_split_into_paragraphs(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Text from the model call before a tool and the one after it do not run together."""
    asks_with_text = tool_call("current_time", {}).model_copy(update={"content": "Let me check."})
    model = ScriptedChatModel(replies=[asks_with_text, AIMessage(content="It is 9 PM.")])
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    assert await run_agent(runner) == "Let me check.\n\nIt is 9 PM."


async def test_endless_tool_calls_stop_at_the_step_limit(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model that never stops calling tools is cut off with a plain message."""
    model = ScriptedChatModel(
        replies=[tool_call("current_time", {}, call_id=f"call-{i}") for i in range(MAX_AGENT_STEPS)]
    )
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    assert await run_agent(runner) == STEP_LIMIT_REPLY


async def test_malformed_tool_call_is_sent_back_to_the_model(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Broken tool-call JSON becomes an error the model sees, so it can try again."""
    broken_call = AIMessage(
        content="",
        invalid_tool_calls=[
            {"name": "current_time", "args": "{oops", "id": "call-1", "error": "bad JSON"}
        ],
    )
    model = ScriptedChatModel(replies=[broken_call, AIMessage(content="Sorry, it is 9 PM.")])
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    assert await run_agent(runner) == "Sorry, it is 9 PM."
    feedback = model.calls[1][-1]
    assert isinstance(feedback, ToolMessage)
    assert "not valid JSON (bad JSON)" in feedback.content


class EmailInput(BaseModel):
    """Input for the fake email tool."""

    to: str


class EmailSetup:
    """A registry with a fake send_email write tool and the time tool, recording every run."""

    def __init__(self, database_session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Register the tools; nothing has been sent or read yet."""
        self.sent: list[str] = []
        self.time_reads = 0
        self.registry = ToolRegistry(database_session_factory)
        self.registry.register(
            Tool(
                name="send_email",
                description="Send an email.",
                input_model=EmailInput,
                access=ToolAccess.WRITE,
                run=self.send_email,
                approval_summary=lambda email: f"Email {email.to}",
            )
        )
        [time_tool] = build_basic_tools(TEST_CLOCK)
        self.registry.register(time_tool.model_copy(update={"run": self.read_time}))

    async def send_email(self, email: EmailInput) -> str:
        """Record the email instead of sending it."""
        self.sent.append(email.to)
        return "sent"

    async def read_time(self, _: BaseModel) -> str:
        """Count time reads, to check read tools do not run twice on resume."""
        self.time_reads += 1
        return TEST_TIME


async def collect(pieces: AsyncIterator[str]) -> str:
    """Join streamed text."""
    return "".join([piece async for piece in pieces])


async def test_write_tool_waits_for_approval_then_runs(
    database_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    database_session: AsyncSession,
) -> None:
    """The run pauses before sending; after approval the email is sent exactly once."""
    setup = EmailSetup(database_session_factory)
    model = ScriptedChatModel(
        replies=[tool_call("send_email", {"to": "boss@example.com"}), AIMessage(content="Sent!")]
    )
    runner = AgentRunner(make_router(model, monkeypatch), setup.registry, InMemorySaver())

    await run_agent(runner)

    [pending] = await runner.pending_actions("test-run")
    assert (pending.tool_name, pending.summary) == ("send_email", "Email boss@example.com")
    assert setup.sent == []
    assert await collect(runner.resume_reply("test-run", approved=True)) == "Sent!"
    assert setup.sent == ["boss@example.com"]
    assert await runner.pending_actions("test-run") == []
    [audit_row] = (await database_session.scalars(select(AuditLogEntry))).all()
    assert (audit_row.tool_name, audit_row.status) == ("send_email", ToolCallStatus.OK)


async def test_rejected_write_tool_never_runs(
    database_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    database_session: AsyncSession,
) -> None:
    """On rejection the tool is skipped, the model is told, and the audit log records it."""
    setup = EmailSetup(database_session_factory)
    model = ScriptedChatModel(
        replies=[tool_call("send_email", {"to": "boss@example.com"}), AIMessage(content="OK.")]
    )
    runner = AgentRunner(make_router(model, monkeypatch), setup.registry, InMemorySaver())
    await run_agent(runner)

    await collect(runner.resume_reply("test-run", approved=False))

    assert setup.sent == []
    assert "owner rejected this action" in model.calls[1][-1].content
    [audit_row] = (await database_session.scalars(select(AuditLogEntry))).all()
    assert audit_row.status == ToolCallStatus.REJECTED


async def test_each_write_call_is_approved_separately_and_reads_run_once(
    database_session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two emails in one step: two pauses, then only the approved one is sent, reads once."""
    setup = EmailSetup(database_session_factory)
    three_calls = AIMessage(
        content="",
        tool_calls=[
            {"name": "current_time", "args": {}, "id": "time"},
            {"name": "send_email", "args": {"to": "a@example.com"}, "id": "first"},
            {"name": "send_email", "args": {"to": "b@example.com"}, "id": "second"},
        ],
    )
    model = ScriptedChatModel(replies=[three_calls, AIMessage(content="Done.")])
    runner = AgentRunner(make_router(model, monkeypatch), setup.registry, InMemorySaver())
    await run_agent(runner)

    [first] = await runner.pending_actions("test-run")
    await collect(runner.resume_reply("test-run", approved=True))
    [second] = await runner.pending_actions("test-run")
    assert (first.summary, second.summary) == ("Email a@example.com", "Email b@example.com")
    assert setup.sent == []
    await collect(runner.resume_reply("test-run", approved=False))

    assert setup.sent == ["a@example.com"]
    assert setup.time_reads == 1


async def test_always_allowed_write_tool_runs_without_asking(
    database_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    database_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """A tool the owner set to "Always allow" runs at once, and is still audited."""
    setup = EmailSetup(database_session_factory)
    always_allowed = AlwaysAllowedFile(tmp_path)
    await always_allowed.allow("send_email")
    model = ScriptedChatModel(
        replies=[tool_call("send_email", {"to": "boss@example.com"}), AIMessage(content="Sent!")]
    )
    router = make_router(model, monkeypatch)
    runner = AgentRunner(router, setup.registry, InMemorySaver(), always_allowed=always_allowed)

    assert await run_agent(runner) == "Sent!"

    assert await runner.pending_actions("test-run") == []
    assert setup.sent == ["boss@example.com"]
    [audit_row] = (await database_session.scalars(select(AuditLogEntry))).all()
    assert (audit_row.tool_name, audit_row.status) == ("send_email", ToolCallStatus.OK)


async def test_always_allow_during_a_paused_step_still_asks_for_the_rest(
    database_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Allowing a tool mid-step does not move the owner's answers onto other actions.

    Two emails wait in one step. "Always allow" on the first must not approve the second:
    the second still asks, and rejecting it means it is never sent.
    """
    setup = EmailSetup(database_session_factory)
    always_allowed = AlwaysAllowedFile(tmp_path)
    two_emails = AIMessage(
        content="",
        tool_calls=[
            {"name": "send_email", "args": {"to": "a@example.com"}, "id": "first"},
            {"name": "send_email", "args": {"to": "b@example.com"}, "id": "second"},
        ],
    )
    model = ScriptedChatModel(replies=[two_emails, AIMessage(content="Done.")])
    router = make_router(model, monkeypatch)
    runner = AgentRunner(router, setup.registry, InMemorySaver(), always_allowed=always_allowed)
    await run_agent(runner)

    await always_allowed.allow("send_email")
    await collect(runner.resume_reply("test-run", approved=True))
    [second] = await runner.pending_actions("test-run")
    await collect(runner.resume_reply("test-run", approved=False))

    assert second.summary == "Email b@example.com"
    assert setup.sent == ["a@example.com"]


async def test_always_allowed_file_adds_removes_and_ignores_a_broken_file(
    tmp_path: Path,
) -> None:
    """Allow and revoke change the saved list; a broken file means nothing is allowed."""
    always_allowed = AlwaysAllowedFile(tmp_path)
    assert await always_allowed.tool_names() == set()

    await always_allowed.allow("send_email")
    await always_allowed.allow("add_todo")
    await always_allowed.revoke("send_email")
    assert await always_allowed.tool_names() == {"add_todo"}

    always_allowed.path.write_text("not json", encoding="utf-8")
    assert await always_allowed.tool_names() == set()


async def test_an_announced_action_without_a_tool_call_gets_one_reminder(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An announced action with no tool call gets a reminder from Grove, and the model acts."""
    model = ScriptedChatModel(
        replies=[
            AIMessage(content="Let me check the time."),
            tool_call("current_time", {}),
            AIMessage(content="It's 9 PM."),
        ]
    )
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    reply = await run_agent(runner)

    assert reply == "Let me check the time.\n\nIt's 9 PM."
    assert "called no tool with it" in model.calls[1][-1].content
    usage = await runner.run_usage("test-run")
    assert usage.model_calls == len(model.calls)


@pytest.mark.parametrize(("tool_ran", "is_empty"), [(None, True), ("schedule_action", False)])
def test_a_promise_to_check_in_is_kept_only_by_scheduling_it(
    tool_ran: str | None, is_empty: bool
) -> None:
    """A promise to check in is true if the job was set in this reply, else it's empty."""
    ran = [tool_call(tool_ran, {}), ToolMessage(content="ok", tool_call_id="1")] if tool_ran else []
    promise = AIMessage(content="You've got this! I'll also check in Thursday evening.")

    step = next_step({"messages": [HumanMessage(content="Interview on Thursday"), *ran, promise]})

    assert (step == CHECK_PROMISE) == is_empty


def test_waiting_for_the_owners_answer_is_not_an_empty_promise() -> None:
    """Waiting for facts leaves nothing to do yet; the same words without a condition do."""
    asked = "Veg or non-veg?\n\nOnce you share that, I'll create the doc."

    assert not ends_with_a_promise(asked)
    assert not ends_with_a_promise("I'll get to know you bit by bit. What do you do for work?")
    assert ends_with_a_promise("Got it. I'll create the doc.")


@pytest.mark.parametrize(
    "replies",
    [
        ["Let me know if you need anything else."],
        ["Let me check.", "Let me check again."],
    ],
)
async def test_normal_endings_and_repeat_promises_get_no_more_reminders(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch, replies: list[str]
) -> None:
    """A normal ending isn't a promise, and the reminder comes at most once per request."""
    model = ScriptedChatModel(replies=[AIMessage(content=reply) for reply in replies])
    runner = AgentRunner(make_router(model, monkeypatch), tool_registry, InMemorySaver())

    await run_agent(runner)

    assert len(model.calls) == len(replies)


async def test_recent_actions_list_only_write_calls_with_their_outcome(
    database_session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audit log gives the sent email (done) and the rejected one; the time read is left out."""
    setup = EmailSetup(database_session_factory)
    three_calls = AIMessage(
        content="",
        tool_calls=[
            {"name": "current_time", "args": {}, "id": "time"},
            {"name": "send_email", "args": {"to": "a@example.com"}, "id": "first"},
            {"name": "send_email", "args": {"to": "b@example.com"}, "id": "second"},
        ],
    )
    model = ScriptedChatModel(replies=[three_calls, AIMessage(content="Done.")])
    runner = AgentRunner(make_router(model, monkeypatch), setup.registry, InMemorySaver())
    await run_agent(runner)
    await collect(runner.resume_reply("test-run", approved=True))
    await collect(runner.resume_reply("test-run", approved=False))

    entries = await setup.registry.recent_actions(TEST_CLOCK.now() - timedelta(days=1), 10)
    section = format_actions_section(entries, setup.registry, TEST_CLOCK.now())

    assert [entry.tool_name for entry in entries] == ["send_email", "send_email"]
    assert section is not None
    assert "send_email · owner rejected it, not done · Email b@example.com" in section
    assert "send_email · done · Email a@example.com" in section
    assert format_actions_section([], setup.registry, TEST_CLOCK.now()) is None


async def test_postgres_checkpointer_saves_each_step(
    tool_registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch, test_checkpointer_url: str
) -> None:
    """With the real Postgres checkpointer, the finished run's messages are saved by run ID."""
    model = ScriptedChatModel(
        replies=[tool_call("current_time", {}), AIMessage(content="It is 9 PM.")]
    )
    async with open_checkpointer(test_checkpointer_url) as checkpointer:
        runner = AgentRunner(make_router(model, monkeypatch), tool_registry, checkpointer)
        run_id = f"checkpoint-test-{id(model)}"
        await run_agent(runner, run_id)

        saved = await checkpointer.aget_tuple({"configurable": {"thread_id": run_id}})

    saved_messages = saved.checkpoint["channel_values"]["messages"]
    assert [message.type for message in saved_messages] == ["human", "ai", "tool", "ai"]


async def test_a_call_that_worked_is_not_run_again_in_the_same_reply(
    database_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A model stuck repeating itself must not send the same email twice; another one is fine."""
    setup = EmailSetup(database_session_factory)
    always_allowed = AlwaysAllowedFile(tmp_path)
    await always_allowed.allow("send_email")
    model = ScriptedChatModel(
        replies=[
            tool_call("send_email", {"to": "boss@example.com"}, "call-1"),
            tool_call("send_email", {"to": "Boss@example.com"}, "call-2"),
            tool_call("send_email", {"to": "mom@example.com"}, "call-3"),
            AIMessage(content="Sent!"),
        ]
    )
    router = make_router(model, monkeypatch)
    runner = AgentRunner(router, setup.registry, InMemorySaver(), always_allowed=always_allowed)

    assert await run_agent(runner) == "Sent!"

    assert setup.sent == ["boss@example.com", "mom@example.com"]
    assert model.calls[2][-1].content == REPEATED_CALL_FEEDBACK


class SearchInput(BaseModel):
    """Words to search for."""

    query: str = ""


async def fake_mail_search(_tool_input: SearchInput) -> str:
    """Answer like a mailbox would."""
    return "1 email from Rahul: running late."


async def test_the_model_can_load_an_app_the_message_did_not_name(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No Gmail words: the first call has no Gmail tools, load_tools adds them for the next."""
    mail_tool = Tool(
        name="google_gmail_search",
        description="Search the owner's email.",
        input_model=SearchInput,
        access=ToolAccess.READ,
        run=fake_mail_search,
        connector="google",
    )
    registry = build_tool_registry(
        database_session_factory,
        TEST_CLOCK,
        make_test_settings(tmp_path),
        ToolOutbox(),
        [mail_tool],
    )
    model = ScriptedChatModel(
        replies=[
            tool_call("load_tools", {"groups": ["gmail"]}),
            tool_call("google_gmail_search", {"query": "Rahul"}, call_id="call-2"),
            AIMessage(content="Rahul says he's running late."),
        ]
    )
    runner = AgentRunner(make_router(model, monkeypatch), registry, InMemorySaver())
    question = [ChatTurn(role=MessageRole.USER, content="What did Rahul say?")]

    reply = "".join([text async for text in runner.stream_reply("load-run", question)])

    first, second, _third = model.tool_sets
    assert "google_gmail_search" not in first and "load_tools" in first
    assert "google_gmail_search" in second
    assert "current_time" in first and "current_time" in second
    assert reply == "Rahul says he's running late."
    async with database_session_factory() as session:
        names = (await session.scalars(select(AuditLogEntry.tool_name))).all()
    assert names == ["load_tools", "google_gmail_search"]


def test_the_doc_guide_is_sent_only_with_the_tool_that_writes_docs() -> None:
    """Other messages don't pay for it, and the owner's words stay as they are."""
    messages = [SystemMessage("You are Grove."), HumanMessage("Make a doc")]
    doc_tool = github_tool("google_docs_create", "Create a doc.")

    with_tool = with_doc_guide(messages, [doc_tool])

    assert with_tool[0].content == f"You are Grove.\n\n{DOC_GUIDE}"
    assert with_tool[1:] == messages[1:]
    assert with_doc_guide(messages, [github_tool("google_docs_read", "Read a doc.")]) == messages


def github_tool(name: str, description: str) -> Tool:
    """A made-up read tool of a big GitHub app."""
    return Tool(
        name=name,
        description=description,
        input_model=SearchInput,
        access=ToolAccess.READ,
        run=fake_mail_search,
        connector="github",
    )


async def test_find_tools_hands_only_the_found_tools_to_the_next_step(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A big app is never sent whole: find_tools adds just the tool the model asked for."""
    github_tools = [
        github_tool("github_list_commits", "List commits in a repository."),
        *[github_tool(f"github_other_{number}", "Something else.") for number in range(11)],
    ]
    settings = make_test_settings(tmp_path)
    registry = build_tool_registry(
        database_session_factory, TEST_CLOCK, settings, ToolOutbox(), github_tools
    )
    model = ScriptedChatModel(
        replies=[
            tool_call("find_tools", {"query": "list commits", "app": "github"}),
            tool_call("github_list_commits", {"query": "grove"}, call_id="call-2"),
            AIMessage(content="Three commits today."),
        ]
    )
    runner = AgentRunner(make_router(model, monkeypatch), registry, InMemorySaver())
    question = [ChatTurn(role=MessageRole.USER, content="What changed today?")]

    reply = "".join([text async for text in runner.stream_reply("find-run", question)])

    first, second, _third = model.tool_sets
    assert "find_tools" in first and "github_list_commits" not in first
    assert "github_list_commits" in second
    assert not any(name.startswith("github_other") for name in second)
    assert reply == "Three commits today."


async def test_a_message_about_an_app_gets_its_tools_from_the_start(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A message about email sends the Gmail tools on the first call, no loading needed."""
    mail_tool = Tool(
        name="google_gmail_search",
        description="Search the owner's email.",
        input_model=SearchInput,
        access=ToolAccess.READ,
        run=fake_mail_search,
        connector="google",
    )
    registry = build_tool_registry(
        database_session_factory,
        TEST_CLOCK,
        make_test_settings(tmp_path),
        ToolOutbox(),
        [mail_tool],
    )
    model = ScriptedChatModel(replies=[AIMessage(content="One unread.")])
    runner = AgentRunner(make_router(model, monkeypatch), registry, InMemorySaver())
    question = [ChatTurn(role=MessageRole.USER, content="Any unread mail?")]

    "".join([text async for text in runner.stream_reply("mail-run", question)])

    assert "google_gmail_search" in model.tool_sets[0]
