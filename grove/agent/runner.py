"""AgentRunner: Grove's agent loop, built with LangGraph. The only place LangGraph is used.

The graph is a loop: call the model; if it asks for tools, run them and call it again; stop
when it answers. A checkpointer saves the state after every step under the run's thread ID,
so a run can later be paused for approval and resumed (Phase 3.6) or recover after a crash.
The checkpointer holds run state only; Grove's long-term memory is MemoryService.

    START -> call_model --(tool calls?)--> run_tools
                 ^   |                         |
                 |   +--(no tool calls)--> END |
                 +-----------------------------+
"""

import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from grove.core.database import MessageRole, ToolAccess, ToolCallStatus
from grove.core.logging import get_logger
from grove.models.config import TaskType
from grove.models.router import ChatTurn, ModelRouter
from grove.tools.registry import Tool, ToolRegistry

logger = get_logger(__name__)

# Named here so the rest of Grove can pass a checkpointer around without importing LangGraph.
Checkpointer = BaseCheckpointSaver

CALL_MODEL = "call_model"
RUN_TOOLS = "run_tools"
# Each model call and each tool round is one step; this stops a model stuck in a loop.
MAX_AGENT_STEPS = 12
STEP_LIMIT_REPLY = "Sorry, that took me too many steps, so I stopped. Could you ask it another way?"
# Until approvals exist (task 3.6), write tools are refused instead of run.
WRITE_TOOL_REFUSAL = (
    "Error: {name} changes things and needs the owner's approval, which is not built yet."
)
INVALID_CALL_FEEDBACK = "Error: your call to {name} was not valid JSON ({error}). Try again."
PARAGRAPH_BREAK = "\n\n"
MILLISECONDS_PER_SECOND = 1000
UNKNOWN_MODEL = "unknown"
LANGCHAIN_MESSAGE_TYPES: dict[MessageRole, type[BaseMessage]] = {
    MessageRole.SYSTEM: SystemMessage,
    MessageRole.USER: HumanMessage,
    MessageRole.ASSISTANT: AIMessage,
}


class AgentState(TypedDict):
    """What the graph passes between steps: the conversation so far."""

    # add_messages appends what a step returns instead of replacing the whole list.
    messages: Annotated[list[AnyMessage], add_messages]


@asynccontextmanager
async def open_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Connect LangGraph's Postgres checkpointer and create its tables if they are missing."""
    async with AsyncPostgresSaver.from_conn_string(database_url) as checkpointer:
        # LangGraph creates and migrates its own tables (checkpoints, ...), not Alembic.
        await checkpointer.setup()
        yield checkpointer


def tool_schema(tool: Tool) -> dict[str, object]:
    """Describe a tool in the function-calling format every provider understands."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_model.model_json_schema(),
        },
    }


def to_langchain_message(turn: ChatTurn) -> BaseMessage:
    """Turn one of Grove's chat turns into the message type LangGraph works with."""
    return LANGCHAIN_MESSAGE_TYPES[turn.role](content=turn.content)


def elapsed_ms(started: float) -> int:
    """Milliseconds since `started` (a time.perf_counter() value)."""
    return round((time.perf_counter() - started) * MILLISECONDS_PER_SECOND)


def count_messages(messages: Sequence[AnyMessage], message_type: type[BaseMessage]) -> int:
    """How many messages of one type a run added, e.g. model replies or tool results."""
    return sum(1 for message in messages if isinstance(message, message_type))


def wants_tools(state: AgentState) -> str:
    """After the model replies: run tools if it asked for any, otherwise finish."""
    last_message = state["messages"][-1]
    if isinstance(last_message, AIMessage) and (
        last_message.tool_calls or last_message.invalid_tool_calls
    ):
        return RUN_TOOLS
    return END


class AgentRunner:
    """Runs the agent loop for one request and streams the reply text."""

    def __init__(
        self,
        model_router: ModelRouter,
        tool_registry: ToolRegistry,
        checkpointer: BaseCheckpointSaver,
    ) -> None:
        """Build the graph once, with the chat model able to call every registered tool."""
        self._tool_registry = tool_registry
        schemas = [tool_schema(tool) for tool in tool_registry.tools()]
        self._model = model_router.get_model_with_tools(TaskType.CHAT, schemas)
        self._graph = self._build_graph(checkpointer)

    def _build_graph(self, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
        """Wire the two steps into a loop."""
        graph = StateGraph(AgentState)
        graph.add_node(CALL_MODEL, self._call_model)
        graph.add_node(RUN_TOOLS, self._run_tools)
        graph.add_edge(START, CALL_MODEL)
        graph.add_conditional_edges(CALL_MODEL, wants_tools, [RUN_TOOLS, END])
        graph.add_edge(RUN_TOOLS, CALL_MODEL)
        return graph.compile(checkpointer=checkpointer)

    async def stream_reply(self, run_id: str, turns: Sequence[ChatTurn]) -> AsyncIterator[str]:
        """Run the agent on a conversation and yield the reply text piece by piece."""
        config: RunnableConfig = {
            "configurable": {"thread_id": run_id},
            "recursion_limit": MAX_AGENT_STEPS,
        }
        start_state = {"messages": [to_langchain_message(turn) for turn in turns]}
        started = time.perf_counter()
        reply_length = 0
        # Sizes and counts only: message text is the owner's personal data, so it is not logged.
        logger.info("agent_run_started", run_id=run_id, prompt_messages=len(turns))
        try:
            async for text in self._stream_text(start_state, config):
                reply_length += len(text)
                yield text
        except GraphRecursionError:
            logger.warning(
                "agent_step_limit_reached",
                run_id=run_id,
                limit=MAX_AGENT_STEPS,
                duration_ms=elapsed_ms(started),
            )
            yield STEP_LIMIT_REPLY
            return
        except Exception as error:
            # Logged here so a failed run shows up with its run ID; the caller still handles it.
            logger.error("agent_run_failed", run_id=run_id, error=repr(error))
            raise
        await self._log_finished_run(run_id, config, len(turns), reply_length, started)

    async def _stream_text(
        self, start_state: AgentState, config: RunnableConfig
    ) -> AsyncIterator[str]:
        """Run the graph and yield only the text the model writes for the owner."""
        last_step: int | None = None
        async for chunk, metadata in self._graph.astream(
            start_state, config, stream_mode="messages"
        ):
            # Streaming models send AIMessageChunks; others send one whole AIMessage.
            text = chunk.text if isinstance(chunk, AIMessage) else ""
            if not text or metadata.get("langgraph_node") != CALL_MODEL:
                continue
            # Text from a later model call (after a tool ran) starts a new paragraph.
            step = metadata.get("langgraph_step")
            if last_step is not None and step != last_step:
                yield PARAGRAPH_BREAK
            last_step = step
            yield text

    async def _log_finished_run(
        self,
        run_id: str,
        config: RunnableConfig,
        prompt_messages: int,
        reply_length: int,
        started: float,
    ) -> None:
        """Log a summary of a finished run, counted from the state the checkpointer saved."""
        saved_state = await self._graph.aget_state(config)
        added_messages = saved_state.values["messages"][prompt_messages:]
        logger.info(
            "agent_run_finished",
            run_id=run_id,
            model_calls=count_messages(added_messages, AIMessage),
            tool_calls=count_messages(added_messages, ToolMessage),
            reply_chars=reply_length,
            duration_ms=elapsed_ms(started),
        )

    async def _call_model(
        self, state: AgentState, config: RunnableConfig
    ) -> dict[str, list[AnyMessage]]:
        """Ask the model for its next move: an answer, or tools to call."""
        started = time.perf_counter()
        reply = await self._model.ainvoke(state["messages"])
        # Token counts are logged now, so cost tracking can later be added from them.
        usage = reply.usage_metadata or {}
        logger.info(
            "agent_model_call",
            run_id=config["configurable"]["thread_id"],
            # Shows when a fallback model answered instead of the main one.
            model=reply.response_metadata.get("model_name", UNKNOWN_MODEL),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            tools_requested=[call["name"] for call in reply.tool_calls],
            invalid_tool_calls=len(reply.invalid_tool_calls),
            duration_ms=elapsed_ms(started),
        )
        return {"messages": [reply]}

    async def _run_tools(
        self, state: AgentState, config: RunnableConfig
    ) -> dict[str, list[AnyMessage]]:
        """Run every tool the model asked for and hand back the results as data."""
        last_message = state["messages"][-1]
        run_id = config["configurable"]["thread_id"]
        results: list[AnyMessage] = [
            ToolMessage(
                content=INVALID_CALL_FEEDBACK.format(name=call["name"], error=call["error"]),
                tool_call_id=call["id"],
                status="error",
            )
            for call in last_message.invalid_tool_calls
        ]
        for call in last_message.tool_calls:
            content, status = await self._run_one_tool(run_id, call["name"], call["args"])
            results.append(ToolMessage(content=content, tool_call_id=call["id"], status=status))
        return {"messages": results}

    async def _run_one_tool(
        self, run_id: str, name: str, arguments: dict[str, object]
    ) -> tuple[str, str]:
        """Run one tool call; return its output and "success" or "error" for the model."""
        tool = self._tool_registry.find(name)
        if tool is not None and tool.access == ToolAccess.WRITE:
            logger.warning("agent_write_tool_refused", run_id=run_id, tool=name)
            return WRITE_TOOL_REFUSAL.format(name=name), "error"
        result = await self._tool_registry.call(run_id, name, arguments)
        status = "success" if result.status == ToolCallStatus.OK else "error"
        return result.output, status
