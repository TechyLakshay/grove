"""Tests for the `ModelRouter`. All models are built offline with fake keys."""

import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from grove.models.config import ModelChoice, ModelsConfig, ModelsSetupError, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter, WrongTaskTypeError

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "GOOGLE_API_KEY": "fake-google-key"}


def make_models_config(chat_provider: str = "groq", chat_model: str = "fake-chat") -> ModelsConfig:
    """Create a models config for tests.

    Args:
        chat_provider: Provider for the chat task.
        chat_model: Model name for the chat task.

    Returns:
        A config where chat uses the given provider and the rest use Groq or Google.
    """
    return ModelsConfig(
        tasks={
            TaskType.CHAT: ModelChoice(provider=chat_provider, model=chat_model),
            TaskType.PLANNING: ModelChoice(provider="groq", model="fake-planning"),
            TaskType.EXTRACTION: ModelChoice(provider="groq", model="fake-extraction"),
            TaskType.EMBEDDING: ModelChoice(provider="google", model="fake-embedding"),
        }
    )


def make_router(models_config: ModelsConfig | None = None) -> ModelRouter:
    """Create a router with the default registry and fake API keys.

    Args:
        models_config: The config to use, or None for the default test config.

    Returns:
        A model router.
    """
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
