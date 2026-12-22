"""Tests for Langfuse tracing: off without keys, and each agent run carries the trace settings."""

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.runner import AgentRunner
from grove.api.app import build_tool_registry
from grove.models.tracing import TRACE_NAME, Tracer, create_tracer
from grove.tools.registry import ToolOutbox
from tests.agent.test_runner import make_router, run_agent
from tests.fakes import TEST_CLOCK, ScriptedChatModel, make_test_settings, tool_call


class RecordingHandler(BaseCallbackHandler):
    """Stands in for Langfuse's handler: records the runs it is told about."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.chains: list[tuple[str | None, dict[str, Any]]] = []
        self.model_calls = 0
        self.tool_calls: list[str] = []

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ANN401 - LangChain's callback signature
    ) -> None:
        """Record the outermost run: its name and metadata become the trace's."""
        if parent_run_id is None:
            self.chains.append((kwargs.get("name"), metadata or {}))

    def on_chat_model_start(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Count model calls."""
        self.model_calls += 1


def test_without_keys_tracing_is_off(tmp_path: Path) -> None:
    """No Langfuse keys in .env: runs get no extra settings and flushing does nothing."""
    tracer = create_tracer(make_test_settings(tmp_path))

    assert not tracer.enabled
    assert tracer.run_config("chat-1", session_id="conversation-1") == {}
    tracer.flush()


def test_a_run_is_named_tagged_with_its_kind_and_grouped_by_conversation() -> None:
    """The chat a run belongs to becomes its Langfuse session; "chat-12" is tagged "chat"."""
    handler = RecordingHandler()
    flushed: list[bool] = []
    tracer = Tracer(handler, lambda: flushed.append(True))

    config = tracer.run_config("chat-12", session_id="conversation-3")
    tracer.flush()

    assert config == {
        "callbacks": [handler],
        "run_name": TRACE_NAME,
        "metadata": {"langfuse_tags": ["chat"], "langfuse_session_id": "conversation-3"},
    }
    assert flushed == [True]


def test_with_keys_langfuse_is_set_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both keys set: a Langfuse client is made with them, nothing is sent until a run."""
    made: list[dict[str, Any]] = []

    class FakeLangfuse:
        """Records how the client was made."""

        def __init__(self, **options: Any) -> None:  # noqa: ANN401
            made.append(options)

        def flush(self) -> None:
            """Nothing to send."""

    monkeypatch.setattr("langfuse.Langfuse", FakeLangfuse)
    settings = make_test_settings(tmp_path).model_copy(
        update={"langfuse_public_key": "pk-test", "langfuse_secret_key": SecretStr("sk-test")}
    )

    tracer = create_tracer(settings, environment="eval")

    assert tracer.enabled
    assert made == [
        {
            "public_key": "pk-test",
            "secret_key": "sk-test",
            "base_url": "https://cloud.langfuse.com",
            "environment": "eval",
        }
    ]


async def test_the_agent_run_reaches_the_tracer_with_its_model_calls(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A whole run (two model calls around a tool) is reported under one named trace."""
    registry = build_tool_registry(
        database_session_factory, TEST_CLOCK, make_test_settings(tmp_path), ToolOutbox()
    )
    model = ScriptedChatModel(
        replies=[tool_call("current_time", {}), AIMessage(content="It is 9 PM.")]
    )
    handler = RecordingHandler()
    runner = AgentRunner(
        make_router(model, monkeypatch), registry, InMemorySaver(), Tracer(handler)
    )

    reply = await run_agent(runner, run_id="chat-7")

    assert reply == "It is 9 PM."
    [(name, metadata)] = handler.chains
    assert name == TRACE_NAME
    assert metadata["langfuse_tags"] == ["chat"]
    assert handler.model_calls == 2
