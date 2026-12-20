"""Fake models shared by several test files, so tests never call a paid API."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.api.chat import PlannerContext
from grove.core.config import Clock, Settings
from grove.core.database import EMBEDDING_DIMENSIONS
from grove.memory.schedules import ScheduleService
from grove.memory.todos import TodoService

# A fixed "now" so date tests never depend on the real day: Thursday 12 Nov 2026, 9pm in India.
TEST_TIMEZONE = ZoneInfo("Asia/Kolkata")
TEST_NOW = datetime(2026, 11, 12, 21, 0, tzinfo=TEST_TIMEZONE)
TEST_CLOCK = Clock(TEST_TIMEZONE, fixed_now=TEST_NOW)
TEST_SEARCH_REGION = "wt-wt"
# Never reached in tests: they replace the browser service with a fake.
TEST_BROWSER_URL = "http://browser.invalid"


def make_test_settings(data_folder: Path) -> Settings:
    """Settings for tests: fake values only, never the real .env file."""
    return Settings(
        _env_file=None,
        postgres_password="test-password",
        grove_data_path=data_folder,
        search_region=TEST_SEARCH_REGION,
        browser_service_url=TEST_BROWSER_URL,
    )


# Keeps every vector non-zero; cosine similarity is undefined for an all-zero vector.
BASELINE_VALUE = 0.01


class KeywordEmbeddings(Embeddings):
    """Fake embeddings with one dimension per known word, so texts sharing words are similar."""

    def __init__(self, vocabulary: list[str], size: int = EMBEDDING_DIMENSIONS) -> None:
        """Use the given words as the meaningful dimensions."""
        self.vocabulary = vocabulary
        self.size = size

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed several texts."""
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        """Embed one text: 1.0 for each vocabulary word it contains."""
        vector = [0.0] * self.size
        vector[-1] = BASELINE_VALUE
        lowered = text.lower()
        for position, word in enumerate(self.vocabulary):
            if word in lowered:
                vector[position] = 1.0
        return vector


class ScriptedChatModel(BaseChatModel):
    """Fake chat model that gives prepared replies in order, e.g. a tool call, then an answer."""

    replies: list[AIMessage]
    # Every list of messages the model was called with, to check what it was shown.
    calls: list[list[BaseMessage]] = []
    # The tool names each call could use (shared by the copies bind_tools makes).
    tool_sets: list[list[str]] = []
    bound_names: list[str] = []

    @property
    def _llm_type(self) -> str:
        """Name LangChain uses for this model type."""
        return "scripted"

    def bind_tools(self, tools: Sequence[object], **_: object) -> "ScriptedChatModel":
        """Accept tools like a real model, remembering their names; the script decides calls."""
        names = [tool["function"]["name"] for tool in tools if isinstance(tool, dict)]
        # A shallow copy shares `calls`, `replies` and `tool_sets` with the original.
        return self.model_copy(update={"bound_names": names})

    def _generate(self, messages: list[BaseMessage], *_: object, **__: object) -> ChatResult:
        """Return the next prepared reply."""
        self.tool_sets.append(list(self.bound_names))
        self.calls.append(list(messages))
        reply = self.replies[len(self.calls) - 1]
        return ChatResult(generations=[ChatGeneration(message=reply)])


def tool_call(name: str, arguments: dict[str, object], call_id: str = "call-1") -> AIMessage:
    """A model reply that asks for one tool call."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": arguments, "id": call_id}])


def make_planner_context(
    session_factory: async_sessionmaker[AsyncSession], clock: Clock = TEST_CLOCK
) -> PlannerContext:
    """The to-do and schedule prompt sections, read from the test database."""
    return PlannerContext(
        TodoService(session_factory, clock), ScheduleService(session_factory, clock)
    )


class FakeRedis:
    """Just enough of Redis for the health checks; `down=True` acts like Redis is unreachable."""

    def __init__(self, down: bool = False) -> None:
        """Start empty."""
        self.values: dict[str, str] = {}
        self.lifetimes: dict[str, timedelta] = {}
        self.down = down

    def _fail_if_down(self) -> None:
        """Raise what the real client raises when Redis can't be reached."""
        if self.down:
            raise RedisConnectionError("Redis is down (test)")

    async def ping(self) -> bool:
        """Answer like Redis does."""
        self._fail_if_down()
        return True

    async def set(self, key: str, value: str, ex: timedelta | None = None) -> None:
        """Save a value; the lifetime is only recorded, never counted down."""
        self._fail_if_down()
        self.values[key] = value
        if ex is not None:
            self.lifetimes[key] = ex

    async def get(self, key: str) -> str | None:
        """Read a value, or None."""
        self._fail_if_down()
        return self.values.get(key)

    async def delete(self, key: str) -> None:
        """Remove a key."""
        self._fail_if_down()
        self.values.pop(key, None)
        self.lifetimes.pop(key, None)

    def expire(self, key: str) -> None:
        """Make a key disappear, as Redis does when its lifetime runs out."""
        self.values.pop(key, None)
