"""Tests for provider adapters and the provider registry."""

import pytest
from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from pydantic import ValidationError

from grove.models.providers import (
    ALL_ADAPTERS,
    DuplicateProviderError,
    ModelPrice,
    ProviderAdapter,
    ProviderRegistry,
    UnknownProviderError,
    build_default_registry,
)

FAKE_API_KEY = "fake-key-for-tests"
FAKE_MODEL_NAME = "fake-model"


def make_adapter(
    name: str = "cloud", api_key_env_var: str | None = "CLOUD_API_KEY"
) -> ProviderAdapter:
    """Create a fake adapter for tests.

    Args:
        name: The provider name.
        api_key_env_var: The API key variable, or None for a provider without a key.

    Returns:
        A provider adapter with one priced model.
    """
    return ProviderAdapter(
        name=name,
        langchain_provider=name,
        package_name=f"langchain-{name}",
        api_key_env_var=api_key_env_var,
        supports_embeddings=False,
        prices={
            "big-model": ModelPrice(
                input_dollars_per_million_tokens=1.0, output_dollars_per_million_tokens=2.0
            )
        },
    )


def set_fake_api_key(adapter: ProviderAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
    """Set a fake API key for the adapter, if it needs one.

    Args:
        adapter: The adapter whose API key variable should be set.
        monkeypatch: Pytest helper that restores the environment after the test.
    """
    if adapter.api_key_env_var is not None:
        monkeypatch.setenv(adapter.api_key_env_var, FAKE_API_KEY)


def test_adapter_with_api_key_set_is_enabled() -> None:
    """A provider is enabled when its API key is present."""
    assert make_adapter().is_enabled({"CLOUD_API_KEY": FAKE_API_KEY})


@pytest.mark.parametrize("environment", [{}, {"CLOUD_API_KEY": ""}, {"CLOUD_API_KEY": "   "}])
def test_adapter_without_api_key_is_disabled(environment: dict[str, str]) -> None:
    """A provider is disabled when its API key is missing, empty, or only spaces."""
    assert not make_adapter().is_enabled(environment)


def test_adapter_that_needs_no_key_is_always_enabled() -> None:
    """A provider with no API key variable (like a local Ollama server) is always enabled."""
    assert make_adapter(api_key_env_var=None).is_enabled({})


def test_price_lookup() -> None:
    """Known models return their price and unknown models return None."""
    adapter = make_adapter()

    assert adapter.price_for("big-model") == ModelPrice(
        input_dollars_per_million_tokens=1.0, output_dollars_per_million_tokens=2.0
    )
    assert adapter.price_for("other-model") is None


def test_negative_price_is_rejected() -> None:
    """Prices cannot be negative."""
    with pytest.raises(ValidationError):
        ModelPrice(input_dollars_per_million_tokens=-1.0, output_dollars_per_million_tokens=0.0)


def test_registry_finds_registered_adapter() -> None:
    """A registered adapter can be found by its name."""
    registry = ProviderRegistry()
    adapter = make_adapter()

    registry.register(adapter)

    assert registry.get("cloud") is adapter


def test_registry_rejects_duplicate_names() -> None:
    """Registering two adapters with the same name fails."""
    registry = ProviderRegistry()
    registry.register(make_adapter())

    with pytest.raises(DuplicateProviderError, match="cloud"):
        registry.register(make_adapter())


def test_unknown_provider_error_lists_known_providers() -> None:
    """Asking for an unknown provider explains which names are valid."""
    registry = ProviderRegistry()
    registry.register(make_adapter("cloud"))
    registry.register(make_adapter("local", api_key_env_var=None))

    with pytest.raises(UnknownProviderError, match="Known providers: cloud, local"):
        registry.get("missing")


def test_enabled_provider_names_only_include_usable_providers() -> None:
    """Only providers with a key set, or needing no key, are listed as enabled."""
    registry = ProviderRegistry()
    registry.register(make_adapter("cloud"))
    registry.register(make_adapter("other_cloud", api_key_env_var="OTHER_API_KEY"))
    registry.register(make_adapter("local", api_key_env_var=None))

    enabled = registry.enabled_provider_names({"CLOUD_API_KEY": FAKE_API_KEY})

    assert enabled == ["cloud", "local"]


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
