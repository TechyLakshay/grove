"""Tests for loading `config/models.yaml`."""

from pathlib import Path

import pytest

from grove.models.config import ModelChoice, TaskType, load_models_config, parse_models_config
from grove.models.errors import ModelsConfigError

PROJECT_MODELS_CONFIG = Path(__file__).parents[2] / "config" / "models.yaml"


def make_raw_config() -> dict[str, dict[str, dict[str, str]]]:
    """Create valid raw config data, as it would come out of the YAML file.

    Returns:
        A dict with one model choice for every task type.
    """
    return {
        "tasks": {
            task_type.value: {"provider": "fake_provider", "model": f"{task_type.value}-model"}
            for task_type in TaskType
        }
    }


def test_valid_config_is_parsed() -> None:
    """Each task type maps to its provider and model."""
    config = parse_models_config(make_raw_config(), source="test")

    assert config.tasks[TaskType.CHAT] == ModelChoice(provider="fake_provider", model="chat-model")


def test_missing_task_type_is_rejected() -> None:
    """Leaving out a task type gives an error naming it."""
    raw_config = make_raw_config()
    del raw_config["tasks"]["embedding"]

    with pytest.raises(ModelsConfigError, match="embedding"):
        parse_models_config(raw_config, source="test")


def test_unknown_task_type_is_rejected() -> None:
    """A misspelled task type is caught instead of silently ignored."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chatt"] = {"provider": "fake_provider", "model": "model"}

    with pytest.raises(ModelsConfigError, match="chatt"):
        parse_models_config(raw_config, source="test")


def test_unknown_field_is_rejected() -> None:
    """A misspelled field like `modle` is caught."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chat"] = {"provider": "fake_provider", "modle": "model"}

    with pytest.raises(ModelsConfigError, match="modle"):
        parse_models_config(raw_config, source="test")


def test_empty_model_name_is_rejected() -> None:
    """A model name cannot be empty."""
    raw_config = make_raw_config()
    raw_config["tasks"]["chat"]["model"] = ""

    with pytest.raises(ModelsConfigError, match="model"):
        parse_models_config(raw_config, source="test")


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
