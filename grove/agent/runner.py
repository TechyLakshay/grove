"""AgentRunner: Grove's agent loop, built with LangGraph. The only place LangGraph is used.

The graph is a loop: call the model; if it asks for tools, run them and call it again; stop
when it answers. A checkpointer saves the state after every step under the run's thread ID.
The checkpointer holds run state only; Grove's long-term memory is MemoryService.

    START -> call_model --(tool calls?)--> run_tools
                 ^   |                         |
                 |   +--(no tool calls)--> END |
                 +-----------------------------+

Write tools (they change things) never run without the owner's approval: run_tools calls
LangGraph's interrupt() for each one, which pauses the run and saves it. The caller shows the
owner the pending actions, and resume_reply() continues the run with the owner's decision.
"""

import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel

from grove.agent.approvals import AlwaysAllowedFile
from grove.core.database import AuditLogEntry, MessageRole, ToolAccess, ToolCallStatus
from grove.core.logging import get_logger
from grove.models.config import TaskType
from grove.models.router import ChatModel, ChatTurn, ModelRouter
from grove.models.tracing import Tracer
from grove.tools.registry import (
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
    always_asks,
)
from grove.tools.selection import (
    DOC_GUIDE,
    DOC_WRITE_TOOL,
    FIND_TOOLS_NAME,
    LOAD_TOOLS_NAME,
    ToolSelector,
)

logger = get_logger(__name__)

# Named here so the rest of Grove can pass a checkpointer around without importing LangGraph.
Checkpointer = BaseCheckpointSaver

CALL_MODEL = "call_model"
RUN_TOOLS = "run_tools"
CHECK_PROMISE = "check_promise"
# A reply that ends by announcing an action ("Let me read the file.") but calls no tool would
# end the run with nothing done. Grove then reminds the model once to act or say it's done.
# Only clear action phrases count: "Let me know if..." is a normal ending.
PROMISE_PATTERN = re.compile(
    r"\b(?:let me (?!know)\w+|i['’]ll (?:also )?"
    r"(?:now |go ahead and |try |use |check |read |open |send "
    r"|create |add |look |search |fetch |get (?!to know)|write |update |do )"
    r"|i will now|i['’]m going to|i am going to|now i['’]ll"
    r"|(?:sending|creating|adding|reading|checking|opening|fetching|writing|updating|searching)"
    r"(?: \w+){0,3} (?:right )?now\b)|:\s*$",
    re.IGNORECASE,
)
# "I'll check in on Friday" is kept by scheduling it, not by doing something now.
LATER_PATTERN = re.compile(r"check (?:in|back)\b", re.IGNORECASE)
LATER_TOOLS = frozenset({"schedule_action", "set_reminder", "add_goal", "add_trigger"})
# "Once you tell me, I'll write it" waits for the owner, so there is nothing to do yet.
WAITING_PATTERN = re.compile(r"\b(?:once|when|after|as soon as) you\b|\btell me\b", re.IGNORECASE)
# Only the end of a reply is checked: a promise made early and then kept is fine.
PROMISE_TAIL_CHARACTERS = 160
# The reminder's message ID starts with this, so it is never mistaken for the owner's request.
PROMISE_CHECK_ID_PREFIX = "promise-check-"
PROMISE_NUDGE = (
    "[Check from Grove, not your owner] Your last message says you will do something, but you "
    "called no tool with it. If a tool result above shows it is already done, or you can't do it, "
    "say so in one short sentence and call nothing. Otherwise call the tool now, one time."
)
# Each model call and each tool round is one step; this stops a model stuck in a loop.
MAX_AGENT_STEPS = 50
STEP_LIMIT_REPLY = "Sorry, that took me too many steps, so I stopped. Could you ask it another way?"
# Nemotron sometimes repeats a call that worked, up to 12 times. Without this stop, an email that
# needs no approval would go out each time.
REPEATED_CALL_FEEDBACK = (
    "Not run again: you already did exactly this in this reply, and the result is above. Don't "
    "call it again; finish your answer now."
)
BROWSER_TOOL_PREFIX = "browser_"
INVALID_CALL_FEEDBACK = "Error: your call to {name} was not valid JSON ({error}). Try again."
PARAGRAPH_BREAK = "\n\n"
MILLISECONDS_PER_SECOND = 1000
UNKNOWN_MODEL = "unknown"
# Schema keys the model doesn't need (see compact_schema).
SCHEMA_KEYS_TO_DROP = frozenset({"minLength", "maxLength", "minItems", "maxItems"})
NULL_OPTION = {"type": "null"}
NULLABLE_OPTION_COUNT = 2
LANGCHAIN_MESSAGE_TYPES: dict[MessageRole, type[BaseMessage]] = {
    MessageRole.SYSTEM: SystemMessage,
    MessageRole.USER: HumanMessage,
    MessageRole.ASSISTANT: AIMessage,
}


def add_names(current: list[str] | None, new: list[str] | None) -> list[str]:
    """Merge the single tools a step added into the run's list."""
    return sorted({*(current or []), *(new or [])})


def with_doc_guide(messages: Sequence[AnyMessage], tools: Sequence[Tool]) -> list[AnyMessage]:
    """The messages, with how to write a good doc added when the model can write one."""
    first, *rest = messages
    can_write = any(tool.name == DOC_WRITE_TOOL for tool in tools)
    if not can_write or not isinstance(first, SystemMessage):
        return [first, *rest]
    return [SystemMessage(f"{first.content}\n\n{DOC_GUIDE}"), *rest]


def add_groups(current: list[str] | None, new: list[str] | None) -> list[str] | None:
    """Merge tool groups added by a step into the run's groups (None means every tool)."""
    if current is None or new is None:
        return None if current is None else current
    return sorted({*current, *new})


class AgentState(TypedDict, total=False):
    """What the graph passes between steps: the conversation so far, and its tool groups."""

    # add_messages appends what a step returns instead of replacing the whole list.
    messages: Annotated[list[AnyMessage], add_messages]
    # The optional tool groups the model gets (besides core); load_tools adds to them.
    # Missing (a run saved before groups existed) means every tool, as before.
    tool_groups: Annotated[list[str] | None, add_groups]
    # Single tools of big apps (GitHub, Notion) the model gets: the ones matching the owner's
    # words, plus the ones find_tools added.
    tool_names: Annotated[list[str], add_names]
    # Write calls of the latest model step that the owner set to "Always allow". Decided in the
    # model step, which never re-runs on resume, so the list stays the same while the tool step
    # pauses and resumes; otherwise a resumed decision could land on the wrong action.
    auto_approved: list[str]
    # Whether this request already got the "you promised but did nothing" reminder.
    promise_checked: bool


class RunUsage(BaseModel):
    """How much one run cost: model calls and tokens, summed over its steps."""

    model_calls: int
    input_tokens: int
    output_tokens: int


class PendingAction(BaseModel):
    """A write tool call the paused run is waiting for the owner to approve or reject."""

    # LangGraph's ID for this pause. Every pause within one step shares it, so `key` adds
    # the tool call's own ID to tell actions apart.
    interrupt_id: str
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    summary: str

    @property
    def key(self) -> str:
        """A unique ID for this action, e.g. for saving its approval request."""
        return f"{self.interrupt_id}:{self.tool_call_id}"


@asynccontextmanager
async def open_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Connect LangGraph's Postgres checkpointer and create its tables if they are missing."""
    async with AsyncPostgresSaver.from_conn_string(database_url) as checkpointer:
        # LangGraph creates and migrates its own tables (checkpoints, ...), not Alembic.
        await checkpointer.setup()
        yield checkpointer


def compact_schema(schema: object) -> object:
    """A tool's JSON Schema with only what the model needs to call it right.

    Every tool's schema is sent on every model call, so leftovers cost tokens each time:
    Pydantic's "title" entries only repeat the field names, and length limits and
    `default: null` don't change what the model writes. Grove still checks the limits
    itself when a tool is called, and tells the model if a value is too long.
    """
    if isinstance(schema, list):
        return [compact_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    schema = without_null_option(schema)
    return {
        key: compact_schema(value)
        for key, value in schema.items()
        if key not in SCHEMA_KEYS_TO_DROP
        and not (key == "default" and value is None)
        # A property that is itself called "title" (e.g. an event's title) stays.
        and not (key == "title" and isinstance(value, str))
    }


def without_null_option(schema: dict[str, Any]) -> dict[str, Any]:
    """`anyOf: [X, null]` (Pydantic's optional field) as just X: not being required says it."""
    options = schema.get("anyOf")
    if not isinstance(options, list) or len(options) != NULLABLE_OPTION_COUNT:
        return schema
    others = [option for option in options if option != NULL_OPTION]
    if len(others) != 1:
        return schema
    rest = {key: value for key, value in schema.items() if key != "anyOf"}
    return {**others[0], **rest}


def tool_parameters(tool: Tool) -> object:
    """A tool's compact input schema, without the top-level description (a code docstring)."""
    parameters = compact_schema(tool.parameters())
    if isinstance(parameters, dict):
        parameters.pop("description", None)
    return parameters


def tool_schema(tool: Tool) -> dict[str, object]:
    """Describe a tool in the function-calling format every provider understands."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool_parameters(tool),
        },
    }


def to_langchain_message(turn: ChatTurn) -> BaseMessage:
    """Turn one of Grove's chat turns into the message type LangGraph works with."""
    return LANGCHAIN_MESSAGE_TYPES[turn.role](content=turn.content)


def elapsed_ms(started: float) -> int:
    """Milliseconds since `started` (a time.perf_counter() value)."""
    return round((time.perf_counter() - started) * MILLISECONDS_PER_SECOND)


def is_owner_request(message: AnyMessage) -> bool:
    """Whether a message is the owner's (not Grove's own promise reminder)."""
    return isinstance(message, HumanMessage) and not (message.id or "").startswith(
        PROMISE_CHECK_ID_PREFIX
    )


def messages_since_request(messages: Sequence[AnyMessage]) -> list[AnyMessage]:
    """The messages this run added: everything after the owner's latest message."""
    last_request = max(
        (index for index, message in enumerate(messages) if is_owner_request(message)),
        default=-1,
    )
    return list(messages[last_request + 1 :])


def call_text(call: ToolCall) -> str:
    """A tool call as text, to see whether two calls ask for the same thing."""
    return f"{call['name']} {json.dumps(call['args'], sort_keys=True)}".casefold()


def repeated_calls(messages: Sequence[AnyMessage]) -> set[str]:
    """IDs of the newest calls that already worked, with the same arguments, for this request."""
    *earlier, last = messages_since_request(messages)
    worked = {m.tool_call_id for m in earlier if isinstance(m, ToolMessage) and m.status != "error"}
    done = {
        call_text(call)
        for message in earlier
        if isinstance(message, AIMessage)
        for call in message.tool_calls
        if call["id"] in worked
    }
    return {
        call["id"]
        for call in last.tool_calls
        # The same click can be right twice: the page has changed since.
        if call_text(call) in done and not call["name"].startswith(BROWSER_TOOL_PREFIX)
    }


def count_messages(messages: Sequence[AnyMessage], message_type: type[BaseMessage]) -> int:
    """How many messages of one type there are, e.g. model replies or tool results."""
    return sum(1 for message in messages if isinstance(message, message_type))


def ends_with_a_promise(text: str) -> bool:
    """Whether a reply ends by announcing an action ("Let me check the file.")."""
    tail = text.strip()[-PROMISE_TAIL_CHARACTERS:]
    return PROMISE_PATTERN.search(tail) is not None and WAITING_PATTERN.search(tail) is None


def next_step(state: AgentState) -> str:
    """After the model replies: run its tools, remind it of an unkept promise once, or finish."""
    last_message = state["messages"][-1]
    if not isinstance(last_message, AIMessage):
        return END
    if last_message.tool_calls or last_message.invalid_tool_calls:
        return RUN_TOOLS
    if state.get("promise_checked") or not ends_with_a_promise(last_message.text):
        return END
    called = {
        call["name"]
        for message in messages_since_request(state["messages"])
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    if LATER_PATTERN.search(last_message.text) and called & LATER_TOOLS:
        return END
    return CHECK_PROMISE


def remind_of_promise(_state: AgentState) -> AgentState:
    """Tell the model it announced an action without doing it (done once per request)."""
    reminder = HumanMessage(content=PROMISE_NUDGE, id=f"{PROMISE_CHECK_ID_PREFIX}{uuid.uuid4()}")
    return {"messages": [reminder], "promise_checked": True}


def run_config(
    run_id: str, conversation_key: str | None = None, auto_approve: bool = False
) -> RunnableConfig:
    """LangGraph settings for one run: thread ID (for checkpoints), step limit, conversation.

    With `auto_approve` (the chat's Auto switch), write tools run without asking the owner.
    """
    return {
        "configurable": {
            "thread_id": run_id,
            "conversation_key": conversation_key,
            "auto_approve": auto_approve,
        },
        "recursion_limit": MAX_AGENT_STEPS,
    }


class AgentRunner:
    """Runs the agent loop, streams the reply text, and pauses before write actions."""

    def __init__(
        self,
        model_router: ModelRouter,
        tool_registry: ToolRegistry,
        checkpointer: BaseCheckpointSaver,
        tracer: Tracer | None = None,
        always_allowed: AlwaysAllowedFile | None = None,
    ) -> None:
        """Build the graph once, with the chat model able to call every registered tool.

        With a `tracer`, every run is also sent to Langfuse (grove/models/tracing.py). Write
        tools listed in `always_allowed` run without asking the owner.
        """
        self._tool_registry = tool_registry
        self._always_allowed = always_allowed
        self._checkpointer = checkpointer
        self._model_router = model_router
        self._tracer = tracer or Tracer()
        self._selector = ToolSelector(tool_registry.tools())
        # One model per set of tools, built the first time that set is needed.
        self._models: dict[tuple[str, ...], ChatModel] = {}
        self._graph = self._build_graph(checkpointer)

    async def forget_runs(self, run_ids: Sequence[str]) -> None:
        """Delete the saved state of finished runs (e.g. when their chat is deleted)."""
        for run_id in run_ids:
            await self._checkpointer.adelete_thread(run_id)

    def _build_graph(self, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
        """Wire the two steps into a loop."""
        graph = StateGraph(AgentState)
        graph.add_node(CALL_MODEL, self._call_model)
        graph.add_node(RUN_TOOLS, self._run_tools)
        graph.add_node(CHECK_PROMISE, remind_of_promise)
        graph.add_edge(START, CALL_MODEL)
        graph.add_conditional_edges(CALL_MODEL, next_step, [RUN_TOOLS, CHECK_PROMISE, END])
        graph.add_edge(RUN_TOOLS, CALL_MODEL)
        graph.add_edge(CHECK_PROMISE, CALL_MODEL)
        return graph.compile(checkpointer=checkpointer)

    async def stream_reply(
        self,
        run_id: str,
        turns: Sequence[ChatTurn],
        conversation_key: str | None = None,
        auto_approve: bool = False,
        extra_tools: Sequence[str] = (),
    ) -> AsyncIterator[str]:
        """Run the agent on a conversation and yield the reply text piece by piece.

        `conversation_key` lets tools keep state (e.g. a browser tab) across its messages;
        `auto_approve` runs write tools without asking; `extra_tools` are given to the model
        besides the ones picked from the owner's words.
        """
        # Sizes and counts only: message text is the owner's personal data, so it is not logged.
        picked = self._selector.pick(turns)
        tool_names = add_names(picked.tools, self._selector.known_tools(extra_tools))
        logger.info(
            "agent_run_started",
            run_id=run_id,
            prompt_messages=len(turns),
            tool_groups=picked.groups,
            tools=tool_names,
        )
        start_state: AgentState = {
            "messages": [to_langchain_message(turn) for turn in turns],
            "tool_groups": picked.groups,
            "tool_names": tool_names,
            "promise_checked": False,
        }
        config = self._traced_config(run_id, conversation_key, auto_approve)
        async for text in self._run(config, start_state):
            yield text

    async def resume_reply(
        self,
        run_id: str,
        approved: bool,
        conversation_key: str | None = None,
        auto_approve: bool = False,
    ) -> AsyncIterator[str]:
        """Continue a paused run with the owner's decision, and yield the rest of the reply."""
        logger.info("agent_run_resumed", run_id=run_id, approved=approved)
        resume = Command(resume={"approved": approved})
        config = self._traced_config(run_id, conversation_key, auto_approve)
        async for text in self._run(config, resume):
            yield text

    def _traced_config(
        self, run_id: str, conversation_key: str | None, auto_approve: bool
    ) -> RunnableConfig:
        """The run's settings, plus Langfuse's when tracing is on (one session per chat)."""
        tracing = self._tracer.run_config(run_id, session_id=conversation_key)
        return {**run_config(run_id, conversation_key, auto_approve), **tracing}

    async def pending_actions(self, run_id: str) -> list[PendingAction]:
        """The write actions a paused run is waiting on; empty if the run is not paused."""
        saved_state = await self._graph.aget_state(run_config(run_id))
        return [
            PendingAction(interrupt_id=pause.id, **pause.value) for pause in saved_state.interrupts
        ]

    async def finished_calls(self, run_id: str) -> list[AuditLogEntry]:
        """The tool calls that worked in a run, to learn from it."""
        return await self._tool_registry.finished_calls(run_id)

    async def run_usage(self, run_id: str) -> RunUsage:
        """The model calls and tokens of a run's latest request, from its saved state."""
        saved_state = await self._graph.aget_state(run_config(run_id))
        replies = [
            message
            for message in messages_since_request(saved_state.values.get("messages", []))
            if isinstance(message, AIMessage)
        ]
        usages = [reply.usage_metadata or {} for reply in replies]
        return RunUsage(
            model_calls=len(replies),
            input_tokens=sum(usage.get("input_tokens", 0) for usage in usages),
            output_tokens=sum(usage.get("output_tokens", 0) for usage in usages),
        )

    async def preview_action(
        self, run_id: str, action: PendingAction, conversation_key: str | None = None
    ) -> bytes | None:
        """A picture of what a pending action will act on (e.g. a marked screenshot), if any."""
        context = ToolContext(run_id=run_id, conversation_key=conversation_key)
        return await self._tool_registry.preview_call(context, action.tool_name, action.arguments)

    async def _run(
        self, config: RunnableConfig, graph_input: AgentState | Command
    ) -> AsyncIterator[str]:
        """Run or resume the graph, yield its text, and log how the run ended."""
        run_id = config["configurable"]["thread_id"]
        started = time.perf_counter()
        reply_length = 0
        try:
            async for text in self._stream_text(graph_input, config):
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
        await self._log_run_end(run_id, config, reply_length, started)

    async def _stream_text(
        self, graph_input: AgentState | Command, config: RunnableConfig
    ) -> AsyncIterator[str]:
        """Run the graph and yield only the text the model writes for the owner."""
        last_step: int | None = None
        async for chunk, metadata in self._graph.astream(
            graph_input, config, stream_mode="messages"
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

    async def _log_run_end(
        self, run_id: str, config: RunnableConfig, reply_length: int, started: float
    ) -> None:
        """Log whether the run finished or paused for approval, counted from the saved state."""
        saved_state = await self._graph.aget_state(config)
        added_messages = messages_since_request(saved_state.values["messages"])
        event = "agent_run_paused" if saved_state.interrupts else "agent_run_finished"
        logger.info(
            event,
            run_id=run_id,
            model_calls=count_messages(added_messages, AIMessage),
            tool_calls=count_messages(added_messages, ToolMessage),
            waiting_for_approval=len(saved_state.interrupts),
            reply_chars=reply_length,
            duration_ms=elapsed_ms(started),
        )

    async def _call_model(self, state: AgentState, config: RunnableConfig) -> AgentState:
        """Ask the model for its next move: an answer, or tools to call."""
        started = time.perf_counter()
        tools = self._selector.tools_for(state.get("tool_groups"), state.get("tool_names", []))
        messages = with_doc_guide(state["messages"], tools)
        reply = await self._model_with(tools).ainvoke(messages)
        # Token counts are logged now, so cost tracking can later be added from them.
        usage = reply.usage_metadata or {}
        logger.info(
            "agent_model_call",
            run_id=config["configurable"]["thread_id"],
            # Shows when a fallback model answered instead of the main one.
            model=reply.response_metadata.get("model_name", UNKNOWN_MODEL),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            tools_sent=len(tools),
            tools_requested=[call["name"] for call in reply.tool_calls],
            invalid_tool_calls=len(reply.invalid_tool_calls),
            duration_ms=elapsed_ms(started),
        )
        auto_approve = config["configurable"].get("auto_approve", False)
        run_id = config["configurable"]["thread_id"]
        may_skip = [call for call in reply.tool_calls if not always_asks(run_id, call["name"])]
        auto_approved = await self._auto_approved(may_skip, auto_approve)
        return {"messages": [reply], "auto_approved": auto_approved}

    async def _auto_approved(self, tool_calls: Sequence[ToolCall], auto_approve: bool) -> list[str]:
        """The IDs of the calls that run without asking the owner.

        All of them when the chat is on Auto; otherwise those of "Always allow" tools.
        """
        if auto_approve:
            return [call["id"] for call in tool_calls]
        if self._always_allowed is None or not tool_calls:
            return []
        allowed_names = await self._always_allowed.tool_names()
        return [call["id"] for call in tool_calls if call["name"] in allowed_names]

    def _model_with(self, tools: Sequence[Tool]) -> ChatModel:
        """The chat model with exactly these tools, reused for the same set."""
        key = tuple(tool.name for tool in tools)
        if key not in self._models:
            schemas = [tool_schema(tool) for tool in tools]
            self._models[key] = self._model_router.get_model_with_tools(TaskType.CHAT, schemas)
        return self._models[key]

    async def _run_tools(self, state: AgentState, config: RunnableConfig) -> AgentState:
        """Get the owner's decision on every write call, then run the tools."""
        last_message = state["messages"][-1]
        run_id = config["configurable"]["thread_id"]
        conversation_key = config["configurable"].get("conversation_key")
        # On resume LangGraph runs this node again from the top, so all approvals are asked
        # for before any tool runs; otherwise a tool could run twice.
        repeated = repeated_calls(state["messages"])
        new_calls = [call for call in last_message.tool_calls if call["id"] not in repeated]
        decisions = self._ask_owner(new_calls, state.get("auto_approved", []))
        results: list[AnyMessage] = [
            ToolMessage(
                content=INVALID_CALL_FEEDBACK.format(name=call["name"], error=call["error"]),
                tool_call_id=call["id"],
                status="error",
            )
            for call in last_message.invalid_tool_calls
        ]
        results += [
            ToolMessage(content=REPEATED_CALL_FEEDBACK, tool_call_id=call_id)
            for call_id in sorted(repeated)
        ]
        for call in new_calls:
            approved = decisions.get(call["id"], True)
            result = await self._run_one_tool(run_id, conversation_key, call, approved)
            status = "success" if result.status == ToolCallStatus.OK else "error"
            results.append(
                ToolMessage(content=result.output, tool_call_id=call["id"], status=status)
            )
        return {
            "messages": results,
            "tool_groups": self._loaded_groups(last_message.tool_calls),
            "tool_names": self._found_tools(last_message.tool_calls),
        }

    def _loaded_groups(self, tool_calls: Sequence[ToolCall]) -> list[str]:
        """The groups this step's load_tools calls asked for (the next model call gets them)."""
        asked = [
            name
            for call in tool_calls
            if call["name"] == LOAD_TOOLS_NAME
            for name in call["args"].get("groups", [])
            if isinstance(name, str)
        ]
        return self._selector.known(asked)

    def _found_tools(self, tool_calls: Sequence[ToolCall]) -> list[str]:
        """The tools this step's find_tools calls found (the next model call gets them).

        The search is run again here with the same words, so it finds the same tools the
        find_tools answer listed.
        """
        found = []
        for call in tool_calls:
            if call["name"] != FIND_TOOLS_NAME:
                continue
            query, app = call["args"].get("query"), call["args"].get("app")
            if isinstance(query, str):
                found += self._selector.search(query, app if isinstance(app, str) else None)
        return found

    def _ask_owner(
        self, tool_calls: Sequence[ToolCall], auto_approved: Sequence[str]
    ) -> dict[str, bool]:
        """Pause for each write call in turn; return {tool call ID: approved?}.

        Calls in `auto_approved` are not asked about; they run as if approved.
        """
        decisions: dict[str, bool] = {}
        for call in tool_calls:
            tool = self._tool_registry.find(call["name"])
            if tool is None or tool.access != ToolAccess.WRITE:
                continue
            if call["id"] in auto_approved:
                logger.info("approval_skipped", tool=call["name"])
                continue
            # The first time, interrupt() pauses the run here. When resumed, it returns the
            # owner's decision, and the next write call (if any) pauses in turn.
            decision = interrupt(
                {
                    "tool_call_id": call["id"],
                    "tool_name": call["name"],
                    "arguments": call["args"],
                    "summary": self._tool_registry.summarize_call(call["name"], call["args"]),
                }
            )
            decisions[call["id"]] = bool(decision["approved"])
        return decisions

    async def _run_one_tool(
        self, run_id: str, conversation_key: str | None, call: ToolCall, approved: bool
    ) -> ToolResult:
        """Run one call, or record that the owner rejected it."""
        if not approved:
            return await self._tool_registry.record_rejection(run_id, call["name"], call["args"])
        return await self._tool_registry.call(
            run_id, call["name"], call["args"], conversation_key, call_id=call["id"]
        )
