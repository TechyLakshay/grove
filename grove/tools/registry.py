"""ToolRegistry: the tools Grove's agent may use. Every call is checked and written to audit_log.

A tool is our own definition (name, description, Pydantic input, read or write access, and an
async function). The agent layer turns these into the format the model needs.
"""

import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import AuditLogEntry, ToolAccess, ToolCallStatus
from grove.core.logging import get_logger

logger = get_logger(__name__)

# Model-facing names: short, lowercase, and the same rules every provider accepts.
TOOL_NAME_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
MILLISECONDS_PER_SECOND = 1000
RECENT_CALL_LIMIT = 50
REJECTED_OUTPUT = "The owner rejected this action, so it was not done."
# Calls to these tools change something, so the same call must never run twice.
CHANGING_ACCESS = (ToolAccess.INTERNAL, ToolAccess.WRITE)

# Takes the validated input model and returns text for the model to read.
ToolFunction = Callable[[Any], Awaitable[str]]
# Takes the validated input model and returns a picture for the owner, or None.
PreviewFunction = Callable[[Any], Awaitable[bytes | None]]


# Start of the name ToolContext gives a chat, followed by its number (conversation-12).
CONVERSATION_KEY_PREFIX = "conversation-"


# Run IDs of the background looks triggers take (grove/workers/triggers.py).
TRIGGER_RUN_PREFIX = "trigger-"
# Runs that do something because a trigger fired. They read text strangers wrote, so every
# write action asks the owner, whatever is on Auto or "Always allow".
TRIGGER_ACTION_PREFIX = "on-trigger-"
# Lets a trigger act without asking, so this itself is never done without asking.
PREAPPROVE_TOOL = "let_trigger_act_alone"
MAX_LOGGED_FULL_OUTPUT = 500


def always_asks(run_id: str, tool_name: str) -> bool:
    """Whether this write call needs the owner's OK even on Auto or "Always allow"."""
    return run_id.startswith(TRIGGER_ACTION_PREFIX) or tool_name == PREAPPROVE_TOOL


class ToolContext(BaseModel):
    """Who a tool call is for: its agent run, and the conversation it belongs to (if any)."""

    run_id: str
    # e.g. "conversation-12": lets a tool keep state across the messages of one conversation.
    conversation_key: str | None = None
    # Read by code instead of the model, so a long answer must not be cut short.
    full_output: bool = False

    @property
    def conversation_id(self) -> int | None:
        """The chat this call belongs to, from its key ("conversation-12" -> 12), if any."""
        key = self.conversation_key or ""
        number = key.removeprefix(CONVERSATION_KEY_PREFIX)
        return int(number) if key.startswith(CONVERSATION_KEY_PREFIX) and number.isdigit() else None

    @property
    def session_key(self) -> str:
        """The key for state that should last a whole conversation (one run if there is none)."""
        return self.conversation_key or self.run_id


# Most tools do not care who they run for; the browser tools use it to keep one tab per
# conversation, and the outbox to know whose reply a picture belongs to. Set only while the
# registry runs or previews a tool.
_current_context: ContextVar[ToolContext | None] = ContextVar("tool_context", default=None)


def tool_context_if_any() -> ToolContext | None:
    """Who the current tool call is for, or None outside a tool call (e.g. in a test)."""
    return _current_context.get()


def current_tool_context() -> ToolContext:
    """Who the current tool call is for; only valid inside a tool call."""
    context = _current_context.get()
    if context is None:
        raise RuntimeError("current_tool_context() was used outside a tool call.")
    return context


class Attachment(BaseModel):
    """A picture a tool made for the owner, sent along with Grove's reply."""

    image: bytes
    caption: str


class ToolOutbox:
    """Holds pictures tools made for the owner until the reply they belong to is sent.

    Tool results only reach the model; this is how a tool (e.g. a screenshot) reaches the owner.
    """

    def __init__(self) -> None:
        """Start empty."""
        self._waiting: dict[str, list[Attachment]] = {}

    def add(self, attachment: Attachment) -> None:
        """Queue a picture for the reply of the current tool call's run."""
        run_id = current_tool_context().run_id
        self._waiting.setdefault(run_id, []).append(attachment)

    def take(self, run_id: str) -> list[Attachment]:
        """Remove and return the pictures waiting for a run's reply."""
        return self._waiting.pop(run_id, [])


class ToolError(Exception):
    """A tool could not do its job, e.g. a web page did not load. The model is told why."""


class DuplicateToolError(Exception):
    """Two tools were registered with the same name."""


class Tool(BaseModel):
    """One action Grove's agent can take."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    name: str = Field(pattern=TOOL_NAME_PATTERN)
    # The model reads this to decide when to use the tool, so say clearly what it is for.
    description: str = Field(min_length=1)
    input_model: type[BaseModel]
    access: ToolAccess
    run: ToolFunction
    # For write tools: a one-line description of a call for the owner to approve, e.g.
    # "Save a note: buy milk". Without it, the tool name and arguments are shown.
    approval_summary: Callable[[Any], str] | None = None
    # For write tools: a picture of what the call will act on (e.g. a screenshot with the
    # button marked), sent with the approval request.
    approval_preview: PreviewFunction | None = None
    # The input as JSON Schema, for tools that come with one (MCP connectors). Without it, the
    # schema is made from input_model.
    parameters_schema: dict[str, Any] | None = None
    # The connector (outside app) this tool came from, e.g. "google"; None for Grove's own.
    # Used to group tools, so the model only gets an app's tools when they are needed.
    connector: str | None = None

    def parameters(self) -> dict[str, Any]:
        """The tool's input as JSON Schema, for the model."""
        if self.parameters_schema is not None:
            return self.parameters_schema
        return self.input_model.model_json_schema()


class ToolResult(BaseModel):
    """What a tool call returned, as text for the model."""

    output: str
    status: ToolCallStatus


def tool_error(message: str) -> ToolResult:
    """A failed call, explained so the model can fix its call or tell the owner."""
    return ToolResult(output=f"Error: {message}", status=ToolCallStatus.ERROR)


def make_call_key(run_id: str, call_id: str | None) -> str | None:
    """The idempotency key of one tool call: its run plus the model's ID for the call."""
    if not call_id:
        return None
    return f"{run_id}:{call_id}"


class ToolRegistry:
    """Holds the tools and is the only way to call them, so no call skips the audit log."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Use the given database for the audit log."""
        self._session_factory = session_factory
        self._tools: dict[str, Tool] = {}

    async def recent_calls(
        self, limit: int = RECENT_CALL_LIMIT, before_id: int | None = None
    ) -> list[AuditLogEntry]:
        """The latest audit log entries, newest first; `before_id` pages further back.

        The looks of triggers, hundreds a day, stay in the log but are left out here.
        """
        statement = (
            select(AuditLogEntry)
            .where(AuditLogEntry.run_id.not_like(f"{TRIGGER_RUN_PREFIX}%"))
            .order_by(AuditLogEntry.id.desc())
            .limit(limit)
        )
        if before_id is not None:
            statement = statement.where(AuditLogEntry.id < before_id)
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def recent_actions(self, since: datetime, limit: int) -> list[AuditLogEntry]:
        """The write calls (sends, saves, changes) made since a time, newest first."""
        statement = (
            select(AuditLogEntry)
            .where(AuditLogEntry.access == ToolAccess.WRITE, AuditLogEntry.created_at >= since)
            .order_by(AuditLogEntry.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def finished_calls(self, run_id: str) -> list[AuditLogEntry]:
        """The calls that worked in one run, oldest first."""
        statement = (
            select(AuditLogEntry)
            .where(AuditLogEntry.run_id == run_id, AuditLogEntry.status == ToolCallStatus.OK)
            .order_by(AuditLogEntry.id)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    def register(self, tool: Tool) -> None:
        """Add a tool."""
        if tool.name in self._tools:
            raise DuplicateToolError(f"A tool named {tool.name!r} is already registered.")
        self._tools[tool.name] = tool

    def tools(self) -> list[Tool]:
        """Return all registered tools."""
        return list(self._tools.values())

    def find(self, name: str) -> Tool | None:
        """Return the tool with this name, if there is one."""
        return self._tools.get(name)

    def summarize_call(self, name: str, arguments: dict[str, object]) -> str:
        """Describe a call in one line, for the owner to approve or reject."""
        tool = self.find(name)
        if tool is not None and tool.approval_summary is not None:
            try:
                return tool.approval_summary(tool.input_model.model_validate(arguments))
            except ValidationError:
                # Bad input still needs a summary; the call itself will fail with the details.
                pass
        details = ", ".join(f"{key}: {value}" for key, value in arguments.items())
        return f"{name} ({details})" if details else name

    async def preview_call(
        self, context: ToolContext, name: str, arguments: dict[str, object]
    ) -> bytes | None:
        """A picture of what a call will act on, or None if the tool has none or it failed."""
        tool = self.find(name)
        if tool is None or tool.approval_preview is None:
            return None
        token = _current_context.set(context)
        try:
            return await tool.approval_preview(tool.input_model.model_validate(arguments))
        except (ValidationError, ToolError) as error:
            # The approval still goes out, just without a picture.
            logger.warning(
                "tool_preview_failed", run_id=context.run_id, tool=name, error=str(error)
            )
            return None
        finally:
            _current_context.reset(token)

    async def record_rejection(
        self, run_id: str, name: str, arguments: dict[str, object]
    ) -> ToolResult:
        """Log a call the owner rejected; the tool is not run."""
        result = ToolResult(output=REJECTED_OUTPUT, status=ToolCallStatus.REJECTED)
        await self._audit(run_id, name, arguments, result, duration_ms=0)
        logger.info("tool_rejected", run_id=run_id, tool=name)
        return result

    async def call(
        self,
        run_id: str,
        name: str,
        arguments: dict[str, object],
        conversation_key: str | None = None,
        call_id: str | None = None,
        full_output: bool = False,
    ) -> ToolResult:
        """Check the input, run the tool, and record the call in the audit log.

        `full_output` is for code that reads the answer as data; the log then keeps its start.
        `call_id` is the model's ID for this call. A call that changes something and already
        ran with the same run and call ID (a retried or resumed run) is not run again.
        """
        call_key = make_call_key(run_id, call_id)
        earlier_result = await self._earlier_result(name, call_key)
        if earlier_result is not None:
            logger.info("tool_call_already_done", run_id=run_id, tool=name)
            return earlier_result
        started = time.perf_counter()
        context = ToolContext(
            run_id=run_id, conversation_key=conversation_key, full_output=full_output
        )
        token = _current_context.set(context)
        try:
            result = await self._run(name, arguments)
        finally:
            _current_context.reset(token)
        duration_ms = round((time.perf_counter() - started) * MILLISECONDS_PER_SECOND)
        logged = result
        if full_output:
            logged = result.model_copy(update={"output": result.output[:MAX_LOGGED_FULL_OUTPUT]})
        await self._audit(run_id, name, arguments, logged, duration_ms, call_key)
        logger.info(
            "tool_called",
            run_id=run_id,
            tool=name,
            status=result.status,
            duration_ms=duration_ms,
        )
        return result

    async def _earlier_result(self, name: str, call_key: str | None) -> ToolResult | None:
        """The saved result if this changing call already ran successfully, else None."""
        tool = self.find(name)
        if call_key is None or tool is None or tool.access not in CHANGING_ACCESS:
            return None
        async with self._session_factory() as session:
            earlier = await session.scalar(
                select(AuditLogEntry).where(
                    AuditLogEntry.call_key == call_key,
                    AuditLogEntry.status == ToolCallStatus.OK,
                )
            )
        if earlier is None:
            return None
        return ToolResult(output=earlier.output, status=ToolCallStatus.OK)

    async def _run(self, name: str, arguments: dict[str, object]) -> ToolResult:
        """Run one tool, turning expected problems into errors the model can read."""
        tool = self.find(name)
        if tool is None:
            available = ", ".join(self._tools) or "none"
            return tool_error(f"there is no tool named {name!r}. Available tools: {available}.")
        try:
            tool_input = tool.input_model.model_validate(arguments)
        except ValidationError as error:
            return tool_error(f"invalid input for {name}: {error}")
        try:
            output = await tool.run(tool_input)
        except ToolError as error:
            return tool_error(str(error))
        return ToolResult(output=output, status=ToolCallStatus.OK)

    async def _audit(
        self,
        run_id: str,
        name: str,
        arguments: dict[str, object],
        result: ToolResult,
        duration_ms: int,
        call_key: str | None = None,
    ) -> None:
        """Write one row to the audit log."""
        tool = self.find(name)
        # An unknown tool did nothing, so it is logged as a read.
        access = tool.access if tool is not None else ToolAccess.READ
        entry = AuditLogEntry(
            run_id=run_id,
            tool_name=name,
            access=access,
            arguments=arguments,
            output=result.output,
            status=result.status,
            duration_ms=duration_ms,
            call_key=call_key,
        )
        async with self._session_factory() as session:
            session.add(entry)
            await session.commit()
