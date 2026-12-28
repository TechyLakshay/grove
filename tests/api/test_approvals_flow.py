"""The whole approval flow through ChatService and the API, with a scripted model."""

import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.approvals import AlwaysAllowedFile, ApprovalNotPendingError, ApprovalStore
from grove.agent.runner import AgentRunner
from grove.api.app import build_tool_registry, create_app
from grove.api.chat import ChatService, collect_reply
from grove.core.database import ApprovalStatus, Channel
from grove.learning.skills import SkillLibrary
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import UserFile
from grove.memory.service import MemoryService
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ChatTurn, ModelRouter
from grove.tools.builtin.notes import NOTES_FILE_NAME
from grove.tools.registry import ToolOutbox
from tests.fakes import (
    TEST_CLOCK,
    KeywordEmbeddings,
    ScriptedChatModel,
    make_planner_context,
    make_test_settings,
    tool_call,
)

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "OPENAI_API_KEY": "fake-openai-key"}
PROJECT_IDENTITY_FILE = Path(__file__).parents[2] / "config" / "identity.md"
NOTE = "Buy milk on the way home"


class SilentExtractor:
    """Stands in for MemoryExtractor; these tests are not about memory."""

    async def learn_from_exchange(
        self,
        user_id: int,
        user_message: str,
        assistant_reply: str,
        earlier_turns: Sequence[ChatTurn] = (),
        source_message_id: int | None = None,
    ) -> None:
        """Learn nothing."""


@pytest.fixture
def chat_service(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> ChatService:
    """A ChatService whose model asks to save a note, then confirms; notes go to tmp_path."""
    replies = [
        tool_call("save_note", {"text": NOTE}).model_copy(update={"content": "On it."}),
        AIMessage(content="Saved it, Sir."),
    ]
    return make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)


def make_chat_service(
    replies: list[AIMessage],
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> ChatService:
    """A ChatService on the test database whose model gives the scripted replies."""
    model = ScriptedChatModel(replies=replies)
    monkeypatch.setattr(router_module, "init_chat_model", lambda *_, **__: model)
    embeddings = KeywordEmbeddings(["shopping"])
    monkeypatch.setattr(router_module, "init_embeddings", lambda *_, **__: embeddings)
    chat_choice = ModelChoice(provider="groq", model="fake-chat")
    models_config = ModelsConfig(
        tasks={
            TaskType.CHAT: chat_choice,
            TaskType.PLANNING: chat_choice,
            TaskType.EXTRACTION: chat_choice,
            TaskType.EMBEDDING: ModelChoice(provider="openai", model="fake-embedding"),
        }
    )
    router = ModelRouter(models_config, build_default_registry(), FAKE_ENVIRONMENT)
    # Shared, as in the app: tools put pictures in, ChatService takes them out for the reply.
    outbox = ToolOutbox()
    registry = build_tool_registry(
        database_session_factory, TEST_CLOCK, make_test_settings(tmp_path), outbox
    )
    always_allowed = AlwaysAllowedFile(tmp_path)
    return ChatService(
        ConversationStore(database_session_factory),
        AgentRunner(router, registry, InMemorySaver(), always_allowed=always_allowed),
        ApprovalStore(database_session_factory, TEST_CLOCK),
        outbox,
        MemoryService(database_session_factory, router, UserFile(tmp_path), TEST_CLOCK),
        make_planner_context(database_session_factory),
        SilentExtractor(),
        PROJECT_IDENTITY_FILE,
        TEST_CLOCK,
        always_allowed,
        SkillLibrary(tmp_path, router),
    )


async def test_two_actions_in_one_step_get_separate_approvals(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LangGraph gives every pause in one step the same ID; each action still gets its own row."""
    two_notes = AIMessage(
        content="",
        tool_calls=[
            {"name": "save_note", "args": {"text": "gym at 7"}, "id": "call-a"},
            {"name": "save_note", "args": {"text": "chai with Rohit"}, "id": "call-b"},
        ],
    )
    chat_service = make_chat_service(
        [two_notes, AIMessage(content="Done.")], database_session_factory, tmp_path, monkeypatch
    )
    conversation_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)

    first = (await chat_service.reply(conversation_id, "save both notes")).approvals[0]
    second = await chat_service.continue_after(await chat_service.decide(first.approval_id, True))
    [second_request] = second.approvals
    end = await chat_service.continue_after(
        await chat_service.decide(second_request.approval_id, False)
    )

    assert second_request.approval_id != first.approval_id
    assert (first.summary, second_request.summary) == (
        "Save a note: gym at 7",
        "Save a note: chai with Rohit",
    )
    assert "gym at 7" in notes_text(tmp_path)
    assert "chai with Rohit" not in notes_text(tmp_path)
    assert end.text == "Done."


def notes_text(folder: Path) -> str:
    """The notes file's text, or "" if nothing was saved."""
    path = folder / NOTES_FILE_NAME
    return path.read_text(encoding="utf-8") if path.exists() else ""


async def test_note_is_saved_only_after_approval(chat_service: ChatService, tmp_path: Path) -> None:
    """The reply asks for approval; the note is written only after the owner approves."""
    conversation_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)

    reply = await chat_service.reply(conversation_id, "note this: buy milk on the way home")

    assert reply.text == "On it."
    [request] = reply.approvals
    assert request.summary == f"Save a note: {NOTE}"
    assert notes_text(tmp_path) == ""
    approval = await chat_service.decide(request.approval_id, approved=True)
    rest = await chat_service.continue_after(approval)
    assert rest.text == "Saved it, Sir."
    assert rest.approvals == []
    assert NOTE in notes_text(tmp_path)


async def test_always_allow_approves_now_and_stops_asking_next_time(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Always allow saves this note, and the next note is saved without an approval card."""
    replies = [
        tool_call("save_note", {"text": NOTE}).model_copy(update={"content": "On it."}),
        AIMessage(content="Saved it, Sir."),
        tool_call("save_note", {"text": "call mom"}),
        AIMessage(content="Saved that too."),
    ]
    chat_service = make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)
    conversation_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)
    [request] = (await chat_service.reply(conversation_id, "note: buy milk")).approvals

    approval = await chat_service.decide(request.approval_id, approved=False, always=True)
    await chat_service.continue_after(approval)
    second = await chat_service.reply(conversation_id, "note: call mom")

    assert approval.status == ApprovalStatus.APPROVED
    assert (second.text, second.approvals) == ("Saved that too.", [])
    assert NOTE in notes_text(tmp_path)
    assert "call mom" in notes_text(tmp_path)


async def test_a_chat_on_auto_runs_actions_without_asking_and_remembers_it(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With Auto on, notes are saved without a card, and the chat stays on Auto."""
    replies = [
        tool_call("save_note", {"text": NOTE}),
        AIMessage(content="Saved it, Sir."),
        tool_call("save_note", {"text": "call mom"}),
        AIMessage(content="Saved that too."),
    ]
    chat_service = make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)
    conversation_id = await chat_service.start_new_conversation(Channel.WEB)

    first = await collect_reply(
        chat_service.stream_reply(conversation_id, "note: buy milk", auto_approve=True)
    )
    second = await chat_service.reply(conversation_id, "note: call mom")

    assert (first.text, first.approvals) == ("Saved it, Sir.", [])
    assert (second.text, second.approvals) == ("Saved that too.", [])
    assert "call mom" in notes_text(tmp_path)


async def test_auto_in_one_chat_does_not_change_another(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auto is per chat: a different chat still asks before saving."""
    replies = [tool_call("save_note", {"text": NOTE}), AIMessage(content="Saved it, Sir.")]
    chat_service = make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)
    auto_chat = await chat_service.start_new_conversation(Channel.WEB)
    await ConversationStore(database_session_factory).set_auto_approve(auto_chat, True)
    other_chat = await chat_service.start_new_conversation(Channel.WEB)

    reply = await chat_service.reply(other_chat, "note: buy milk")

    [request] = reply.approvals
    assert request.summary == f"Save a note: {NOTE}"
    assert notes_text(tmp_path) == ""


async def test_rejected_note_is_not_saved_and_cannot_be_approved_later(
    chat_service: ChatService, tmp_path: Path
) -> None:
    """After a rejection nothing is written, and a later approval of the same request fails."""
    conversation_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)
    reply = await chat_service.reply(conversation_id, "note this: buy milk")
    request_id = reply.approvals[0].approval_id

    await chat_service.continue_after(await chat_service.decide(request_id, approved=False))

    assert notes_text(tmp_path) == ""
    with pytest.raises(ApprovalNotPendingError, match="already rejected"):
        await chat_service.decide(request_id, approved=True)


def parse_events(response_text: str) -> list[tuple[str, object]]:
    """Turn a Server-Sent Events body into (event name, decoded data) pairs."""
    events = []
    for block in response_text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((fields["event"], json.loads(fields["data"])))
    return events


@pytest.fixture
async def client(chat_service: ChatService) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for the app, wired to the test chat service."""
    app = create_app()
    app.state.chat_service = chat_service
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_api_streams_an_approval_event_and_accepts_one_decision(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    """/chat ends with an `approval` event; the first decision streams on, a second gets 409."""
    chat_events = parse_events((await client.post("/chat", json={"message": "note it"})).text)
    approval = next(data for name, data in chat_events if name == "approval")

    decision = await client.post(f"/approvals/{approval['approval_id']}", json={"approved": True})
    again = await client.post(f"/approvals/{approval['approval_id']}", json={"approved": True})

    tokens = [data for name, data in parse_events(decision.text) if name == "token"]
    assert "".join(tokens) == "Saved it, Sir."
    assert NOTE in notes_text(tmp_path)
    assert again.status_code == 409
    assert "already approved" in again.json()["detail"]
