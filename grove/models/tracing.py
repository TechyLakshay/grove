"""Langfuse tracing: each agent run becomes one trace with every model call and tool call.

Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set in .env (see docs/tracing.md).
A trace holds the messages and tool results, so it leaves this machine: turn tracing on only
with a Langfuse you trust (your own self-hosted one, or Langfuse Cloud with test data).

It lives in the model layer because Langfuse plugs into LangChain as a callback handler.
"""

from collections.abc import Callable
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from grove.core.config import Settings
from grove.core.logging import get_logger

logger = get_logger(__name__)

# The name every agent run gets in Langfuse; the run kind ("chat", "eval", ...) is a tag.
TRACE_NAME = "grove-agent-run"
MISSING_PACKAGE_MESSAGE = (
    "LANGFUSE_PUBLIC_KEY is set, but the langfuse package is not installed. "
    "Run: uv sync --extra all"
)


def run_kind(run_id: str) -> str:
    """The kind of run from its ID, e.g. "chat" for "chat-755"."""
    return run_id.split("-", 1)[0]


class Tracer:
    """Gives agent runs the settings that send them to Langfuse, or nothing when it is off."""

    def __init__(
        self,
        callback_handler: BaseCallbackHandler | None = None,
        send_waiting: Callable[[], None] | None = None,
    ) -> None:
        """Trace through Langfuse's callback handler (None: tracing is off).

        `send_waiting` sends traces still queued in the background (Langfuse's flush).
        """
        self._callback_handler = callback_handler
        self._send_waiting = send_waiting

    @property
    def enabled(self) -> bool:
        """Whether runs are traced."""
        return self._callback_handler is not None

    def run_config(self, run_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Extra LangChain run settings: the Langfuse callback, the trace's name, session, tags.

        `session_id` groups the runs of one conversation together in Langfuse.
        """
        if self._callback_handler is None:
            return {}
        metadata: dict[str, Any] = {"langfuse_tags": [run_kind(run_id)]}
        if session_id is not None:
            metadata["langfuse_session_id"] = session_id
        return {"callbacks": [self._callback_handler], "run_name": TRACE_NAME, "metadata": metadata}

    def flush(self) -> None:
        """Send traces still waiting in the background, e.g. before the program exits."""
        if self._send_waiting is not None:
            self._send_waiting()


def create_tracer(settings: Settings, environment: str | None = None) -> Tracer:
    """A Tracer for Langfuse when both keys are in .env, otherwise one that does nothing.

    `environment` labels the traces in Langfuse (default: APP_ENV, e.g. "development").
    """
    if settings.langfuse_public_key is None or settings.langfuse_secret_key is None:
        return Tracer()
    # Imported here: Langfuse is an optional package, needed only when tracing is on.
    try:
        from langfuse import Langfuse
        from langfuse.langchain import CallbackHandler
    except ImportError as error:
        raise RuntimeError(MISSING_PACKAGE_MESSAGE) from error
    langfuse = Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=settings.langfuse_base_url,
        environment=environment or settings.app_env.value,
    )
    logger.info("tracing_enabled", base_url=settings.langfuse_base_url)
    return Tracer(CallbackHandler(public_key=settings.langfuse_public_key), langfuse.flush)
