"""Tests for MemoryService, using fake keyword embeddings and the test database."""

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import Memory, MemoryKind
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import Preference, UserFile
from grove.memory.service import EmbeddingSizeError, MemoryService
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter
from tests.fakes import TEST_CLOCK, TEST_NOW, KeywordEmbeddings

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "OPENAI_API_KEY": "fake-openai-key"}
VOCABULARY = ["tea", "coffee", "pune", "sister", "python", "interview"]


def make_router(embeddings: KeywordEmbeddings, monkeypatch: pytest.MonkeyPatch) -> ModelRouter:
    """A router whose embedding model is the given fake."""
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
    return ModelRouter(models_config, build_default_registry(), FAKE_ENVIRONMENT)


@pytest.fixture
def memory_service(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> MemoryService:
    """A MemoryService on the test database, a temporary data folder, and fake embeddings."""
    model_router = make_router(KeywordEmbeddings(VOCABULARY), monkeypatch)
    return MemoryService(database_session_factory, model_router, UserFile(tmp_path), TEST_CLOCK)


@pytest.fixture
async def owner_id(database_session_factory: async_sessionmaker[AsyncSession]) -> int:
    """The ID of the owner user in the test database."""
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    return owner.id


async def test_search_finds_memories_by_meaning(
    memory_service: MemoryService, owner_id: int
) -> None:
    """The memory that matches the question comes first."""
    for content in ["Owner drinks green tea", "Owner's sister lives in Pune", "Owner uses Python"]:
        await memory_service.add_memory(owner_id, content, MemoryKind.FACT)

    results = await memory_service.search_memories(owner_id, "Where does my sister live?", limit=2)

    assert results[0].content == "Owner's sister lives in Pune"
    assert len(results) == 2


async def test_duplicate_memory_is_not_stored_twice(
    memory_service: MemoryService, owner_id: int
) -> None:
    """Saying the same thing again does not create a second memory."""
    first = await memory_service.add_memory(owner_id, "Owner drinks tea", MemoryKind.FACT)
    second = await memory_service.add_memory(owner_id, "owner drinks TEA", MemoryKind.FACT)

    assert first is not None
    assert second is None
    assert len(await memory_service.recent_memories(owner_id)) == 1


async def test_forget_memory_deletes_it(memory_service: MemoryService, owner_id: int) -> None:
    """A forgotten memory is gone, and forgetting it again reports nothing to forget."""
    memory = await memory_service.add_memory(owner_id, "Owner has an interview", MemoryKind.EVENT)

    assert await memory_service.forget_memory(owner_id, memory.id)
    assert await memory_service.recent_memories(owner_id) == []
    assert not await memory_service.forget_memory(owner_id, memory.id)


async def test_preferences_go_to_the_markdown_file(memory_service: MemoryService) -> None:
    """Preferences are saved, read back, and forgotten through the service."""
    await memory_service.upsert_preference(Preference(key="reply_length", value="short"))

    profile = await memory_service.get_profile()

    assert profile.find("reply_length").value == "short"
    assert await memory_service.forget_preference("reply_length")


async def test_wrong_embedding_size_gives_a_clear_error(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner_id: int,
) -> None:
    """An embedding model with the wrong vector size is reported, not silently stored."""
    model_router = make_router(KeywordEmbeddings(VOCABULARY, size=8), monkeypatch)
    service = MemoryService(database_session_factory, model_router, UserFile(tmp_path), TEST_CLOCK)

    with pytest.raises(EmbeddingSizeError, match="1536"):
        await service.add_memory(owner_id, "Owner drinks tea", MemoryKind.FACT)


async def test_context_has_preferences_and_the_relevant_memory(
    memory_service: MemoryService, owner_id: int
) -> None:
    """The prompt section lists preferences and puts the matching memory first, with its date."""
    await memory_service.upsert_preference(Preference(key="reply_length", value="short"))
    await memory_service.add_memory(owner_id, "Owner's sister lives in Pune", MemoryKind.FACT)
    await memory_service.add_memory(owner_id, "Owner drinks green tea", MemoryKind.FACT)

    context = await memory_service.build_context(owner_id, "Which tea should I buy?")

    assert "- reply_length: short" in context
    relevant_section = context.split("Relevant memories:")[1]
    assert relevant_section.strip().splitlines()[0].endswith("Owner drinks green tea")
    assert "(learned " in relevant_section


async def test_context_is_none_when_nothing_is_known(
    memory_service: MemoryService, owner_id: int
) -> None:
    """With no preferences and no memories, nothing is added to the prompt."""
    assert await memory_service.build_context(owner_id, "hello") is None


async def test_unrelated_memories_stay_out_of_the_prompt(
    memory_service: MemoryService, owner_id: int
) -> None:
    """Only memories that share meaning with the message are used, not the nearest at any cost."""
    await memory_service.add_memory(owner_id, "Owner drinks green tea", MemoryKind.FACT)
    await memory_service.add_memory(owner_id, "Owner's sister lives in Pune", MemoryKind.FACT)

    memories = await memory_service.relevant_memories(owner_id, "Which tea should I buy?")

    assert [memory.content for memory in memories] == ["Owner drinks green tea"]


async def test_old_events_stay_out_of_the_prompt(
    memory_service: MemoryService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An event from 40 days ago is no longer news; a fact that old still counts."""
    event = await memory_service.add_memory(owner_id, "Owner had tea with sister", MemoryKind.EVENT)
    fact = await memory_service.add_memory(owner_id, "Owner drinks green tea", MemoryKind.FACT)
    forty_days_ago = TEST_NOW - timedelta(days=40)
    async with database_session_factory() as session:
        await session.execute(
            update(Memory)
            .where(Memory.id.in_([event.id, fact.id]))
            .values(created_at=forty_days_ago)
        )
        await session.commit()

    memories = await memory_service.relevant_memories(owner_id, "tea")

    assert [memory.content for memory in memories] == ["Owner drinks green tea"]


async def test_about_owner_context_uses_their_own_words(
    memory_service: MemoryService, tmp_path: Path
) -> None:
    """The owner's "About me" text becomes its own prompt section; empty means no section."""
    assert await memory_service.about_owner_context() is None

    (tmp_path / "user.md").write_text("# About me\n\n- Call me: boss\n", encoding="utf-8")

    context = await memory_service.about_owner_context()
    assert context.startswith("About your owner, in their own words.")
    assert context.endswith("- Call me: boss")


async def test_a_pinned_memory_is_in_every_prompt_and_an_edit_is_found_by_its_new_words(
    memory_service: MemoryService, owner_id: int
) -> None:
    """A pin beats relevance; changed text gets a new embedding; others' memories are safe."""
    tea = await memory_service.add_memory(owner_id, "Owner drinks tea", MemoryKind.FACT)
    await memory_service.add_memory(owner_id, "Owner writes python", MemoryKind.FACT)

    await memory_service.update_memory(owner_id, tea.id, pinned=True)
    changed = await memory_service.update_memory(owner_id, tea.id, content="Owner drinks coffee")

    assert changed.pinned
    context = await memory_service.build_context(owner_id, "python question")
    assert "Owner drinks coffee" in context and "Owner writes python" in context
    about_coffee = await memory_service.build_context(owner_id, "coffee?")
    assert about_coffee.count("Owner drinks coffee") == 1
    [closest, *_] = await memory_service.search_memories(owner_id, "coffee")
    assert closest.id == tea.id
    assert await memory_service.update_memory(owner_id + 1, tea.id, content="Changed") is None
