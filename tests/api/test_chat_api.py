"""Tests for the `/chat` endpoint, using a fake model and the test database."""

import json
import re
from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from grove.agent.approvals import ApprovalStore
from grove.agent.runner import AgentRunner
from grove.api.app import build_tool_registry, create_app
from grove.api.chat import (
    ChatService,
    IdentityFileError,
    away_section,
    build_chat_turns,
    load_identity,
)
from grove.core.database import Channel, MessageRole
from grove.core.health import HealthChecker, WorkerHeartbeat
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import UserFile
from grove.memory.service import MemoryService
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ChatTurn, ModelRouter
from grove.tools.registry import ToolOutbox
from tests.fakes import (
    TEST_CLOCK,
    TEST_NOW,
    FakeRedis,
    KeywordEmbeddings,
    make_planner_context,
    make_test_settings,
)

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "GOOGLE_API_KEY": "fake-google-key"}
PROJECT_IDENTITY_FILE = Path(__file__).parents[2] / "config" / "identity.md"
SENT_STAMP = re.compile(r"^\[sent [^\]]+\] ")


class EchoChatModel(BaseChatModel):
    """Fake model that replies with how many messages it got and the last one, word by word."""

    @property
    def _llm_type(self) -> str:
        """Name LangChain uses for this model type."""
        return "echo"

    def bind_tools(self, tools: Sequence[object], **_: object) -> "EchoChatModel":
        """Accept tools like a real model; the echo model never calls them."""
        return self

    def _reply_words(self, messages: list[BaseMessage]) -> list[str]:
        """The reply, split into words."""
        # The owner's messages start with "[sent 13:06] "; dropped so tests stay readable.
        last_message = SENT_STAMP.sub("", messages[-1].text)
        return f"got {len(messages)} messages, last: {last_message}".split(" ")

    def _generate(self, messages: list[BaseMessage], *_: object, **__: object) -> ChatResult:
        """Return the whole reply at once."""
        reply = AIMessage(content=" ".join(self._reply_words(messages)))
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def _stream(
        self, messages: list[BaseMessage], *_: object, **__: object
    ) -> Iterator[ChatGenerationChunk]:
        """Return the reply one word at a time, like a real streaming model."""
        for index, word in enumerate(self._reply_words(messages)):
            piece = word if index == 0 else f" {word}"
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))


def make_models_config() -> ModelsConfig:
    """Groq for every chat task, Google for embeddings."""
    chat_choice = ModelChoice(provider="groq", model="fake-chat")
    return ModelsConfig(
        tasks={
            TaskType.CHAT: chat_choice,
            TaskType.PLANNING: chat_choice,
            TaskType.EXTRACTION: chat_choice,
            TaskType.EMBEDDING: ModelChoice(provider="google", model="fake-embedding"),
        }
    )


class RecordingExtractor:
    """Stands in for MemoryExtractor and records each exchange it was asked to learn from."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.exchanges: list[tuple[str, str]] = []
        self.earlier_contents: list[list[str]] = []

    async def learn_from_exchange(
        self,
        user_id: int,
        user_message: str,
        assistant_reply: str,
        earlier_turns: Sequence[ChatTurn] = (),
        source_message_id: int | None = None,
    ) -> None:
        """Record the exchange and its earlier messages instead of calling a model."""
        self.exchanges.append((user_message, assistant_reply))
        self.earlier_contents.append([turn.content for turn in earlier_turns])


@pytest.fixture
def extractor() -> RecordingExtractor:
    """A memory extractor that only records what it receives."""
    return RecordingExtractor()


@pytest.fixture
def chat_service(
    database_session_factory: async_sessionmaker[AsyncSession],
    extractor: RecordingExtractor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> ChatService:
    """A ChatService on the test database with the echo model and fake embeddings."""
    monkeypatch.setattr(router_module, "init_chat_model", lambda *_, **__: EchoChatModel())
    monkeypatch.setattr(
        router_module, "init_embeddings", lambda *_, **__: KeywordEmbeddings(["tea"])
    )
    model_router = ModelRouter(make_models_config(), build_default_registry(), FAKE_ENVIRONMENT)
    memory_service = MemoryService(
        database_session_factory, model_router, UserFile(tmp_path), TEST_CLOCK
    )
    agent_runner = AgentRunner(
        model_router,
        build_tool_registry(
            database_session_factory, TEST_CLOCK, make_test_settings(tmp_path), ToolOutbox()
        ),
        InMemorySaver(),
    )
    return ChatService(
        ConversationStore(database_session_factory),
        agent_runner,
        ApprovalStore(database_session_factory, TEST_CLOCK),
        ToolOutbox(),
        memory_service,
        make_planner_context(database_session_factory),
        extractor,
        PROJECT_IDENTITY_FILE,
        TEST_CLOCK,
    )


@pytest.fixture
def redis() -> FakeRedis:
    """A fake Redis for the health check."""
    return FakeRedis()


@pytest.fixture
async def client(
    chat_service: ChatService, redis: FakeRedis, test_database_url: str
) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for the app, wired to the test chat service."""
    app = create_app()
    # Set the services directly instead of running startup, which would read the real .env.
    app.state.chat_service = chat_service
    engine = create_async_engine(test_database_url)
    app.state.health_checker = HealthChecker(engine, redis, WorkerHeartbeat(redis, TEST_CLOCK))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await engine.dispose()


def parse_events(response_text: str) -> list[tuple[str, object]]:
    """Turn a Server-Sent Events body into (event name, decoded data) pairs."""
    events = []
    for block in response_text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((fields["event"], json.loads(fields["data"])))
    return events


async def send_chat(client: httpx.AsyncClient, payload: dict[str, object]) -> list:
    """Post a chat message and return the parsed events."""
    response = await client.post("/chat", json=payload)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_events(response.text)


async def test_chat_streams_the_reply_in_pieces(client: httpx.AsyncClient) -> None:
    """The reply arrives as several token events between `conversation` and `done`."""
    events = await send_chat(client, {"message": "hello"})

    names = [name for name, _ in events]
    assert names[0] == "conversation"
    assert names[-1] == "done"
    tokens = [data for name, data in events if name == "token"]
    assert len(tokens) > 1
    # System prompt + the user's message.
    assert "".join(tokens) == "got 2 messages, last: hello"


async def test_chat_saves_both_messages(
    client: httpx.AsyncClient, database_session: AsyncSession
) -> None:
    """The user's message and the full reply are stored."""
    await send_chat(client, {"message": "hello"})

    rows = (await database_session.execute(text("SELECT role, content FROM messages"))).all()

    assert [tuple(row) for row in rows] == [
        ("user", "hello"),
        ("assistant", "got 2 messages, last: hello"),
    ]


async def test_follow_up_message_sends_the_history(client: httpx.AsyncClient) -> None:
    """A second message in the same conversation reaches the model with the earlier turns."""
    first_events = await send_chat(client, {"message": "first"})
    conversation_id = first_events[0][1]["conversation_id"]

    events = await send_chat(client, {"message": "second", "conversation_id": conversation_id})

    tokens = [data for name, data in events if name == "token"]
    # System prompt + first message + first reply + second message.
    assert "".join(tokens) == "got 4 messages, last: second"


async def test_unknown_conversation_returns_404(client: httpx.AsyncClient) -> None:
    """A conversation ID that does not exist is rejected before streaming starts."""
    response = await client.post("/chat", json={"message": "hello", "conversation_id": 999})

    assert response.status_code == 404
    assert "999" in response.json()["detail"]


async def test_empty_message_is_rejected(client: httpx.AsyncClient) -> None:
    """An empty message is a validation error."""
    response = await client.post("/chat", json={"message": ""})

    assert response.status_code == 422


async def test_health_reports_each_part(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    """Database and Redis up: 200 and "ok", with the worker's state alongside."""
    await WorkerHeartbeat(redis, TEST_CLOCK).beat()

    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "redis": "ok",
        "worker": "running",
    }


async def test_health_is_503_when_redis_is_down(
    client: httpx.AsyncClient, redis: FakeRedis
) -> None:
    """A part the server needs is down: 503, so Docker and monitors see it as unhealthy."""
    redis.down = True

    response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["status"] == "unhealthy"
    assert response.json()["redis"] == "down"


async def test_each_exchange_is_sent_for_learning(
    client: httpx.AsyncClient, chat_service: ChatService, extractor: RecordingExtractor
) -> None:
    """After the reply, the exchange goes to memory extraction in the background."""
    await send_chat(client, {"message": "my sister lives in Pune"})
    await chat_service.wait_for_background_tasks()

    assert extractor.exchanges == [
        ("my sister lives in Pune", "got 2 messages, last: my sister lives in Pune")
    ]
    assert extractor.earlier_contents == [[]]


async def test_small_talk_is_not_sent_for_learning(
    client: httpx.AsyncClient, chat_service: ChatService, extractor: RecordingExtractor
) -> None:
    """A short message without anything about the owner costs no extraction call."""
    await send_chat(client, {"message": "ok thanks"})
    await chat_service.wait_for_background_tasks()

    assert extractor.exchanges == []


async def test_extraction_sees_the_earlier_messages(
    client: httpx.AsyncClient, chat_service: ChatService, extractor: RecordingExtractor
) -> None:
    """A follow-up's extraction gets the earlier exchange, to resolve words like "that"."""
    first_events = await send_chat(client, {"message": "I watch Suits"})
    conversation_id = first_events[0][1]["conversation_id"]

    await send_chat(client, {"message": "I miss that series", "conversation_id": conversation_id})
    await chat_service.wait_for_background_tasks()

    assert extractor.earlier_contents[1] == ["I watch Suits", "got 2 messages, last: I watch Suits"]


def test_system_prompt_is_identity_then_rules_then_knowledge() -> None:
    """One system message: the identity, the fixed rules, today, then memories and tasks."""
    turns = build_chat_turns(
        "You are TestGrove.",
        ["Preferences:\n- drink: tea", None, "Open tasks:\n- #1 Demo"],
        [],
        TEST_NOW,
    )

    assert len(turns) == 1
    assert turns[0].role == MessageRole.SYSTEM
    content = turns[0].content
    assert content.startswith("You are TestGrove.\n\n## Rules that always apply")
    assert "It is now Thursday, 2026-11-12, 21:00 IST where your owner is." in content
    assert content.endswith("- drink: tea\n\nOpen tasks:\n- #1 Demo")


def test_owner_messages_show_when_they_were_sent() -> None:
    """Today's messages get the time, older ones the day too; Grove's replies get nothing."""
    history = [
        SimpleNamespace(
            role=MessageRole.USER, content="hi", created_at=TEST_NOW - timedelta(days=1)
        ),
        SimpleNamespace(role=MessageRole.ASSISTANT, content="hello", created_at=TEST_NOW),
        SimpleNamespace(role=MessageRole.USER, content="what time is it?", created_at=TEST_NOW),
    ]

    turns = build_chat_turns("You are TestGrove.", [], history, TEST_NOW)

    assert [turn.content for turn in turns[1:]] == [
        "[sent Wed 11 Nov 21:00] hi",
        "hello",
        "[sent 21:00] what time is it?",
    ]


def test_only_a_long_time_away_is_mentioned() -> None:
    """Yesterday is normal; five days is worth a warm word; the first message ever is neither."""
    assert away_section(None, TEST_NOW) is None
    assert away_section(TEST_NOW - timedelta(days=1), TEST_NOW) is None
    assert "5 days ago" in (away_section(TEST_NOW - timedelta(days=5), TEST_NOW) or "")


async def test_identity_edits_apply_without_restart(tmp_path: Path) -> None:
    """The identity file is read fresh each time, so a change shows up on the next message."""
    identity_file = tmp_path / "identity.md"
    identity_file.write_text("You are Grove.", encoding="utf-8")
    first = await load_identity(identity_file)

    identity_file.write_text("You are Grove, and you speak like a pirate.", encoding="utf-8")

    assert first == "You are Grove."
    assert await load_identity(identity_file) == "You are Grove, and you speak like a pirate."


@pytest.mark.parametrize(("file_name", "content"), [("missing.md", None), ("empty.md", "  \n")])
async def test_bad_identity_file_gives_a_clear_error(
    tmp_path: Path, file_name: str, content: str | None
) -> None:
    """A missing or empty identity file is reported plainly."""
    identity_file = tmp_path / file_name
    if content is not None:
        identity_file.write_text(content, encoding="utf-8")

    with pytest.raises(IdentityFileError, match=file_name):
        await load_identity(identity_file)


async def test_project_identity_file_loads() -> None:
    """The real config/identity.md in the repo is present and describes Grove."""
    identity = await load_identity(PROJECT_IDENTITY_FILE)

    assert identity.startswith("# Grove")


async def test_latest_conversation_is_continued(chat_service: ChatService) -> None:
    """Without /new, Telegram keeps using the same conversation, even after a restart."""
    first_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)

    second_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)

    assert first_id == second_id


async def test_new_conversation_becomes_the_latest(chat_service: ChatService) -> None:
    """After /new, later messages go to the new conversation."""
    old_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)

    new_id = await chat_service.start_new_conversation(Channel.TELEGRAM)

    assert new_id != old_id
    assert await chat_service.continue_latest_conversation(Channel.TELEGRAM) == new_id


async def test_reply_returns_the_whole_text(chat_service: ChatService) -> None:
    """The non-streaming reply joins all the pieces."""
    conversation_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)

    reply = await chat_service.reply(conversation_id, "hello")

    assert reply.text == "got 2 messages, last: hello"
    assert reply.approvals == []
