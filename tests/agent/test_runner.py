"""Tests for the agent loop, with a scripted fake model so every step is predictable."""

import pytest
import structlog
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.runner import STEP_LIMIT_REPLY, AgentRunner, open_checkpointer
from grove.api.app import build_tool_registry
from grove.core.database import AuditLogEntry, MessageRole, ToolAccess
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ChatTurn, ModelRouter
from grove.tools.registry import Tool, ToolRegistry
from tests.fakes import (
    TEST_BROWSER_URL,
    TEST_CLOCK,
    TEST_SEARCH_REGION,
    ScriptedChatModel,
    tool_call,
)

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
def tool_registry(database_session_factory: async_sessionmaker[AsyncSession]) -> ToolRegistry:
    """Grove's real tools (the time tool), logging to the test database."""
    return build_tool_registry(
        database_session_factory, TEST_CLOCK, TEST_SEARCH_REGION, TEST_BROWSER_URL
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
        replies=[tool_call("current_time", {}, call_id=f"call-{i}") for i in range(20)]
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


async def test_write_tools_are_refused_until_approvals_exist(
    database_session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool that changes things is never run yet; the model is told it needs approval."""
    sent: list[str] = []

    async def send_email(email: EmailInput) -> str:
        """Record the email instead of sending it."""
        sent.append(email.to)
        return "sent"

    registry = ToolRegistry(database_session_factory)
    registry.register(
        Tool(
            name="send_email",
            description="Send an email.",
            input_model=EmailInput,
            access=ToolAccess.WRITE,
            run=send_email,
        )
    )
    model = ScriptedChatModel(
        replies=[tool_call("send_email", {"to": "boss@example.com"}), AIMessage(content="Okay.")]
    )
    runner = AgentRunner(make_router(model, monkeypatch), registry, InMemorySaver())

    await run_agent(runner)

    assert sent == []
    assert "needs the owner's approval" in model.calls[1][-1].content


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
