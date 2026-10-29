"""Tests for loading `config/models.yaml` and the startup checks."""

from pathlib import Path

import pytest
import yaml

from grove.models.config import (
    ModelChoice,
    ModelsConfig,
    ModelsConfigError,
    ModelsSetupError,
    ProviderModel,
    TaskType,
    check_models_setup,
    load_models_config,
)
from grove.models.providers import ProviderAdapter, ProviderRegistry, build_default_registry

PROJECT_MODELS_CONFIG = Path(__file__).parents[2] / "config" / "models.yaml"
ALL_KEYS_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "GOOGLE_API_KEY": "fake-google-key"}


def make_raw_config() -> dict[str, dict[str, dict[str, str]]]:
    """Valid config data, as it would come out of the YAML file."""
    return {
        "tasks": {
            task_type.value: {"provider": "fake_provider", "model": f"{task_type.value}-model"}
            for task_type in TaskType
        }
    }


def write_config_file(folder: Path, raw_config: object) -> Path:
    """Write config data to a YAML file and return its path."""
    config_file = folder / "models.yaml"
    config_file.write_text(yaml.safe_dump(raw_config), encoding="utf-8")
    return config_file


def make_models_config(**overrides: ModelChoice) -> ModelsConfig:
    """A valid config (Groq everywhere, Google for embeddings), with optional overrides."""
    tasks = {
        TaskType.CHAT: ModelChoice(provider="groq", model="fake-chat"),
        TaskType.PLANNING: ModelChoice(provider="groq", model="fake-planning"),
        TaskType.EXTRACTION: ModelChoice(provider="groq", model="fake-extraction"),
        TaskType.EMBEDDING: ModelChoice(provider="google", model="fake-embedding"),
    }
    for task_name, choice in overrides.items():
        tasks[TaskType(task_name)] = choice
    return ModelsConfig(tasks=tasks)


def test_valid_config_is_loaded(tmp_path: Path) -> None:
    """Each task type maps to its provider and model."""
    config = load_models_config(write_config_file(tmp_path, make_raw_config()))

    assert config.tasks[TaskType.CHAT] == ModelChoice(provider="fake_provider", model="chat-model")


def test_missing_task_type_is_rejected(tmp_path: Path) -> None:
    """Leaving out a task type gives an error naming it."""
    raw_config = make_raw_config()
    del raw_config["tasks"]["embedding"]

    with pytest.raises(ModelsConfigError, match="embedding"):
        load_models_config(write_config_file(tmp_path, raw_config))


def test_unknown_task_type_is_rejected(tmp_path: Path) -> None:
    """A misspelled task type is caught instead of silently ignored."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chatt"] = {"provider": "fake_provider", "model": "model"}

    with pytest.raises(ModelsConfigError, match="chatt"):
        load_models_config(write_config_file(tmp_path, raw_config))


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    """A misspelled field like `modle` is caught."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chat"] = {"provider": "fake_provider", "modle": "model"}

    with pytest.raises(ModelsConfigError, match="modle"):
        load_models_config(write_config_file(tmp_path, raw_config))


def test_empty_model_name_is_rejected(tmp_path: Path) -> None:
    """A model name cannot be empty."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chat"]["model"] = ""

    with pytest.raises(ModelsConfigError, match="model"):
        load_models_config(write_config_file(tmp_path, raw_config))


def test_missing_file_gives_clear_error(tmp_path: Path) -> None:
    """A missing file is reported with its path."""
    with pytest.raises(ModelsConfigError, match="not found"):
        load_models_config(tmp_path / "missing.yaml")


def test_invalid_yaml_gives_clear_error(tmp_path: Path) -> None:
    """Broken YAML is reported as invalid YAML."""
    config_file = tmp_path / "models.yaml"
    config_file.write_text("tasks: [unclosed", encoding="utf-8")

    with pytest.raises(ModelsConfigError, match="not valid YAML"):
        load_models_config(config_file)


def test_project_models_config_is_valid() -> None:
    """The real `config/models.yaml` in the repo loads without errors."""
    config = load_models_config(PROJECT_MODELS_CONFIG)

    assert set(config.tasks) == set(TaskType)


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


def test_fallbacks_are_loaded_in_order(tmp_path: Path) -> None:
    """Fallbacks are read from YAML and keep their order."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chat"]["fallbacks"] = [
        {"provider": "first_backup", "model": "model-a"},
        {"provider": "second_backup", "model": "model-b"},
    ]

    config = load_models_config(write_config_file(tmp_path, raw_config))

    providers = [model.provider for model in config.tasks[TaskType.CHAT].all_models()]
    assert providers == ["fake_provider", "first_backup", "second_backup"]


def test_fallbacks_are_optional(tmp_path: Path) -> None:
    """A task without fallbacks has an empty fallback list."""
    config = load_models_config(write_config_file(tmp_path, make_raw_config()))

    assert config.tasks[TaskType.CHAT].fallbacks == ()


def test_embedding_fallbacks_are_rejected(tmp_path: Path) -> None:
    """The embedding task cannot have fallbacks, since mixed vectors break memory search."""
    raw_config = make_raw_config()
    raw_config["tasks"]["embedding"]["fallbacks"] = [{"provider": "other", "model": "other"}]

    with pytest.raises(ModelsConfigError, match="embedding task cannot have fallbacks"):
        load_models_config(write_config_file(tmp_path, raw_config))


def test_fallback_provider_is_checked_too() -> None:
    """A fallback whose provider has no key is reported at startup."""
    fallback = ProviderModel(provider="openai", model="fake-fallback")
    config = make_models_config(
        chat=ModelChoice(provider="groq", model="fake-chat", fallbacks=(fallback,))
    )

    with pytest.raises(ModelsSetupError, match="OPENAI_API_KEY is not set"):
        check_models_setup(config, build_default_registry(), ALL_KEYS_ENVIRONMENT)
