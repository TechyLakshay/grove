"""Tests for the startup checks in `grove.models.validation`."""

import pytest

from grove.models.adapters.base import ProviderAdapter
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.errors import ModelsSetupError
from grove.models.registry import ProviderRegistry, build_default_registry
from grove.models.router import ModelRouter
from grove.models.validation import check_models_setup

ALL_KEYS_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "GOOGLE_API_KEY": "fake-google-key"}


def make_models_config(**overrides: ModelChoice) -> ModelsConfig:
    """Create a valid models config, replacing some task types if asked.

    Args:
        **overrides: Model choices keyed by task type name, for example `chat=...`.

    Returns:
        A config where every task uses Groq, except embedding which uses Google.
    """
    tasks = {
        TaskType.CHAT: ModelChoice(provider="groq", model="fake-chat"),
        TaskType.PLANNING: ModelChoice(provider="groq", model="fake-planning"),
        TaskType.EXTRACTION: ModelChoice(provider="groq", model="fake-extraction"),
        TaskType.EMBEDDING: ModelChoice(provider="google", model="fake-embedding"),
    }
    for task_name, choice in overrides.items():
        tasks[TaskType(task_name)] = choice
    return ModelsConfig(tasks=tasks)


def test_valid_setup_passes() -> None:
    """No error when every provider is known, has a key, and is installed."""
    check_models_setup(make_models_config(), build_default_registry(), ALL_KEYS_ENVIRONMENT)


def test_missing_api_key_names_the_variable() -> None:
    """A missing key is reported with the variable to set."""
    with pytest.raises(ModelsSetupError, match="GROQ_API_KEY is not set"):
        check_models_setup(
            make_models_config(), build_default_registry(), {"GOOGLE_API_KEY": "fake-key"}
        )


def test_unknown_provider_is_reported() -> None:
    """A typo in a provider name is reported with the task it belongs to."""
    config = make_models_config(chat=ModelChoice(provider="gorq", model="fake-chat"))

    with pytest.raises(ModelsSetupError, match="Task 'chat': Unknown provider 'gorq'"):
        check_models_setup(config, build_default_registry(), ALL_KEYS_ENVIRONMENT)


def test_embedding_provider_without_embeddings_is_reported() -> None:
    """Using Groq for embeddings is caught, since Groq has no embedding models."""
    config = make_models_config(embedding=ModelChoice(provider="groq", model="fake-embedding"))

    with pytest.raises(ModelsSetupError, match="does not offer embeddings"):
        check_models_setup(config, build_default_registry(), ALL_KEYS_ENVIRONMENT)


def test_missing_package_is_reported_with_install_command() -> None:
    """A provider whose package is not installed gets a command to fix it."""
    registry = ProviderRegistry()
    registry.register(
        ProviderAdapter(
            name="not_installed",
            langchain_provider="not_installed",
            package_name="langchain-package-that-does-not-exist",
            api_key_env_var=None,
            supports_embeddings=True,
        )
    )
    choice = ModelChoice(provider="not_installed", model="fake-model")
    config = ModelsConfig(tasks=dict.fromkeys(TaskType, choice))

    with pytest.raises(ModelsSetupError, match="uv sync --extra not_installed"):
        check_models_setup(config, registry, {})


def test_all_problems_are_reported_together() -> None:
    """Several problems show up in one error, so they can all be fixed at once."""
    config = make_models_config(chat=ModelChoice(provider="gorq", model="fake-chat"))

    with pytest.raises(ModelsSetupError) as error_info:
        check_models_setup(config, build_default_registry(), {})

    message = str(error_info.value)
    assert "gorq" in message
    assert "GROQ_API_KEY" in message
    assert "GOOGLE_API_KEY" in message


def test_router_checks_setup_when_created() -> None:
    """Creating a router with a missing key fails straight away."""
    with pytest.raises(ModelsSetupError, match="GROQ_API_KEY"):
        ModelRouter(make_models_config(), build_default_registry(), environment={})
