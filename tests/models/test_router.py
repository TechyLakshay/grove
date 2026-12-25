"""Tests for the `ModelRouter`. All models are built offline with fake keys."""

import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable, RunnableLambda, RunnableWithFallbacks
from pydantic import BaseModel

from grove.models import router as router_module
from grove.models.config import (
    ModelChoice,
    ModelsConfig,
    ModelsSetupError,
    ProviderModel,
    TaskType,
)
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter, WrongTaskTypeError
from tests.fakes import KeywordEmbeddings

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "GOOGLE_API_KEY": "fake-google-key"}
GOOGLE_FALLBACK = ProviderModel(provider="google", model="fake-fallback")


class FakeProviderDownError(Exception):
    """Stands in for a provider outage in tests."""


def fake_init_chat_model(model: str, model_provider: str, **_: str) -> Runnable:
    """Build a fake model: Groq always fails, every other provider answers with its name."""

    def answer(_: object) -> AIMessage:
        """Fail for Groq, otherwise reply."""
        if model_provider == "groq":
            raise FakeProviderDownError("groq is down")
        return AIMessage(content=f"{model_provider}/{model}")

    return RunnableLambda(answer)


def make_models_config(
    chat_provider: str = "groq",
    chat_model: str = "fake-chat",
    chat_fallbacks: tuple[ProviderModel, ...] = (),
) -> ModelsConfig:
    """Create a models config for tests."""
    return ModelsConfig(
        tasks={
            TaskType.CHAT: ModelChoice(
                provider=chat_provider, model=chat_model, fallbacks=chat_fallbacks
            ),
            TaskType.PLANNING: ModelChoice(provider="groq", model="fake-planning"),
            TaskType.EXTRACTION: ModelChoice(provider="groq", model="fake-extraction"),
            TaskType.EMBEDDING: ModelChoice(provider="google", model="fake-embedding"),
        }
    )


def make_router(models_config: ModelsConfig | None = None) -> ModelRouter:
    """Create a router with the default registry and fake API keys."""
    return ModelRouter(
        models_config=models_config or make_models_config(),
        registry=build_default_registry(),
        environment=FAKE_ENVIRONMENT,
    )


def test_get_model_returns_the_configured_model() -> None:
    """The chat task gets a Groq model with the configured name and API key."""
    model = make_router().get_model(TaskType.CHAT)

    assert isinstance(model, BaseChatModel)
    assert type(model).__name__ == "ChatGroq"
    assert model.model_name == "fake-chat"
    assert model.groq_api_key.get_secret_value() == "fake-groq-key"


def test_switching_provider_only_needs_a_config_change() -> None:
    """Changing the config's provider changes the model class, with no code changes."""
    router = make_router(make_models_config(chat_provider="ollama", chat_model="fake-local"))

    model = router.get_model(TaskType.CHAT)

    assert type(model).__name__ == "ChatOllama"
    assert model.model == "fake-local"


def test_models_are_built_once_and_reused() -> None:
    """Asking twice for the same task type returns the same model object."""
    router = make_router()

    assert router.get_model(TaskType.CHAT) is router.get_model(TaskType.CHAT)
    assert router.get_model(TaskType.CHAT) is not router.get_model(TaskType.PLANNING)


def test_get_embeddings_returns_the_configured_embeddings_model() -> None:
    """The embedding task gets a Google embeddings model, built once."""
    router = make_router()

    embeddings = router.get_embeddings()

    assert isinstance(embeddings, Embeddings)
    assert type(embeddings).__name__ == "GoogleGenerativeAIEmbeddings"
    assert router.get_embeddings() is embeddings


def test_get_model_rejects_the_embedding_task() -> None:
    """The embedding task must go through get_embeddings()."""
    with pytest.raises(WrongTaskTypeError, match="get_embeddings"):
        make_router().get_model(TaskType.EMBEDDING)


def test_router_checks_setup_when_created() -> None:
    """Creating a router with a missing key fails straight away."""
    with pytest.raises(ModelsSetupError, match="GROQ_API_KEY"):
        ModelRouter(make_models_config(), build_default_registry(), environment={})


def test_task_without_fallbacks_is_not_wrapped() -> None:
    """With no fallbacks, the plain chat model is returned."""
    model = make_router().get_model(TaskType.CHAT)

    assert isinstance(model, BaseChatModel)


def test_fallbacks_wrap_the_main_model() -> None:
    """The main model is tried first, then each fallback, which can use another provider."""
    router = make_router(make_models_config(chat_fallbacks=(GOOGLE_FALLBACK,)))

    model = router.get_model(TaskType.CHAT)

    assert isinstance(model, RunnableWithFallbacks)
    assert type(model.runnable).__name__ == "ChatGroq"
    assert [type(fallback).__name__ for fallback in model.fallbacks] == ["ChatGoogleGenerativeAI"]
    assert model.fallbacks[0].model == "fake-fallback"


def test_fallback_answers_when_main_provider_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """When Groq fails, the Google fallback gives the answer."""
    monkeypatch.setattr(router_module, "init_chat_model", fake_init_chat_model)
    router = make_router(make_models_config(chat_fallbacks=(GOOGLE_FALLBACK,)))

    reply = router.get_model(TaskType.CHAT).invoke("hello")

    assert reply.content == "google_genai/fake-fallback"


def test_error_is_raised_when_every_model_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the main model and all fallbacks fail, the error reaches the caller."""
    monkeypatch.setattr(router_module, "init_chat_model", fake_init_chat_model)
    groq_fallback = ProviderModel(provider="groq", model="fake-groq-fallback")
    router = make_router(make_models_config(chat_fallbacks=(groq_fallback,)))

    with pytest.raises(FakeProviderDownError):
        router.get_model(TaskType.CHAT).invoke("hello")


async def test_embed_texts_returns_one_vector_per_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each text becomes one vector, and the same text always gives the same vector."""
    fake_embeddings = KeywordEmbeddings(vocabulary=["tea", "pune"], size=8)
    monkeypatch.setattr(router_module, "init_embeddings", lambda *_, **__: fake_embeddings)
    router = make_router()

    vectors = await router.embed_texts(["likes tea", "lives in Pune", "likes tea"])

    assert [len(vector) for vector in vectors] == [8, 8, 8]
    assert vectors[0] == vectors[2]
    assert await router.embed_query("likes tea") == vectors[0]


async def test_structured_replies_use_each_providers_json_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Groq gets its JSON option; the Google fallback, which has none, still answers."""
    options_seen: dict[str, dict[str, object]] = {}

    def init(model: str, model_provider: str, **_: str) -> Runnable:
        """A model that records its call options; Groq is down."""

        def answer(_: object, **options: object) -> AIMessage:
            """Remember the options, then fail for Groq or reply with JSON."""
            options_seen[model_provider] = options
            if model_provider == "groq":
                raise FakeProviderDownError("groq is down")
            return AIMessage(content='{"passed": true}')

        return RunnableLambda(answer)

    class Verdict(BaseModel):
        """A tiny structured reply."""

        passed: bool

    monkeypatch.setattr(router_module, "init_chat_model", init)
    router = make_router(make_models_config(chat_fallbacks=(GOOGLE_FALLBACK,)))

    verdict = await router.generate_structured(TaskType.CHAT, [], Verdict)

    assert verdict.passed
    assert options_seen["groq"] == {"response_format": {"type": "json_object"}}
    assert options_seen["google_genai"] == {}
