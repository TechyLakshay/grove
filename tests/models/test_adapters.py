"""Tests for the built-in provider adapters."""

import pytest
from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from grove.models.adapters import ALL_ADAPTERS
from grove.models.adapters.base import ProviderAdapter
from grove.models.registry import build_default_registry

FAKE_API_KEY = "fake-key-for-tests"
FAKE_MODEL_NAME = "fake-model"


def set_fake_api_key(adapter: ProviderAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
    """Set a fake API key for the adapter, if it needs one.

    Args:
        adapter: The adapter whose API key variable should be set.
        monkeypatch: Pytest helper that restores the environment after the test.
    """
    if adapter.api_key_env_var is not None:
        monkeypatch.setenv(adapter.api_key_env_var, FAKE_API_KEY)


def test_default_registry_contains_all_built_in_providers() -> None:
    """The default registry knows the five built-in providers."""
    registry = build_default_registry()

    assert registry.provider_names() == ["anthropic", "google", "groq", "ollama", "openai"]


def test_embedding_support_matches_providers() -> None:
    """Only OpenAI, Google, and Ollama offer embeddings."""
    embedding_providers = [adapter.name for adapter in ALL_ADAPTERS if adapter.supports_embeddings]

    assert sorted(embedding_providers) == ["google", "ollama", "openai"]


@pytest.mark.parametrize("adapter", ALL_ADAPTERS, ids=lambda adapter: adapter.name)
def test_adapter_builds_a_langchain_chat_model(
    adapter: ProviderAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LangChain accepts the adapter's provider name and builds a chat model offline."""
    set_fake_api_key(adapter, monkeypatch)

    model = init_chat_model(FAKE_MODEL_NAME, model_provider=adapter.langchain_provider)

    assert isinstance(model, BaseChatModel)


@pytest.mark.parametrize(
    "adapter",
    [adapter for adapter in ALL_ADAPTERS if adapter.supports_embeddings],
    ids=lambda adapter: adapter.name,
)
def test_embedding_adapter_builds_a_langchain_embeddings_model(
    adapter: ProviderAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LangChain accepts the adapter's provider name for embeddings too."""
    set_fake_api_key(adapter, monkeypatch)

    embeddings = init_embeddings(FAKE_MODEL_NAME, provider=adapter.langchain_provider)

    assert isinstance(embeddings, Embeddings)
