"""ToolRegistry: the tools Grove's agent may use. Every call is checked and written to audit_log.

A tool is our own definition (name, description, Pydantic input, read or write access, and an
async function). The agent layer turns these into the format the model needs.
"""

import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import AuditLogEntry, ToolAccess, ToolCallStatus
from grove.core.logging import get_logger

logger = get_logger(__name__)

# Model-facing names: short, lowercase, and the same rules every provider accepts.
TOOL_NAME_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
MILLISECONDS_PER_SECOND = 1000
REJECTED_OUTPUT = "The owner rejected this action, so it was not done."

# Takes the validated input model and returns text for the model to read.
ToolFunction = Callable[[Any], Awaitable[str]]
# Takes the validated input model and returns a picture for the owner, or None.
PreviewFunction = Callable[[Any], Awaitable[bytes | None]]


class ToolContext(BaseModel):
    """Who a tool call is for: its agent run, and the conversation it belongs to (if any)."""

    run_id: str
    # e.g. "conversation-12": lets a tool keep state across the messages of one conversation.
    conversation_key: str | None = None

    @property
    def session_key(self) -> str:
        """The key for state that should last a whole conversation (one run if there is none)."""
        return self.conversation_key or self.run_id


# Most tools do not care who they run for; the browser tools use it to keep one tab per
# conversation, and the outbox to know whose reply a picture belongs to. Set only while the
# registry runs or previews a tool.
_current_context: ContextVar[ToolContext | None] = ContextVar("tool_context", default=None)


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


class ToolResult(BaseModel):
    """What a tool call returned, as text for the model."""

    output: str
    status: ToolCallStatus


def tool_error(message: str) -> ToolResult:
    """A failed call, explained so the model can fix its call or tell the owner."""
    return ToolResult(output=f"Error: {message}", status=ToolCallStatus.ERROR)


class ToolRegistry:
    """Holds the tools and is the only way to call them, so no call skips the audit log."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Use the given database for the audit log."""
        self._session_factory = session_factory
        self._tools: dict[str, Tool] = {}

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
    ) -> ToolResult:
        """Check the input, run the tool, and record the call in the audit log."""
        started = time.perf_counter()
        token = _current_context.set(ToolContext(run_id=run_id, conversation_key=conversation_key))
        try:
            result = await self._run(name, arguments)
        finally:
            _current_context.reset(token)
        duration_ms = round((time.perf_counter() - started) * MILLISECONDS_PER_SECOND)
        await self._audit(run_id, name, arguments, result, duration_ms)
        logger.info(
            "tool_called",
            run_id=run_id,
            tool=name,
            status=result.status,
            duration_ms=duration_ms,
        )
        return result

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
        )
        async with self._session_factory() as session:
            session.add(entry)
            await session.commit()
