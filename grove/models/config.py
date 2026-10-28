"""Loading and validating `config/models.yaml`, which picks a model for each task type."""

from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from grove.models.errors import ModelsConfigError


class TaskType(StrEnum):
    """The kinds of work Grove sends to a model. Each one can use a different model."""

    CHAT = "chat"
    PLANNING = "planning"
    EXTRACTION = "extraction"
    EMBEDDING = "embedding"


class ModelChoice(BaseModel):
    """The provider and model chosen for one task type."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)


class ModelsConfig(BaseModel):
    """The whole `models.yaml` file: one model choice per task type."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tasks: dict[TaskType, ModelChoice]

    @field_validator("tasks")
    @classmethod
    def check_every_task_type_is_set(
        cls, tasks: dict[TaskType, ModelChoice]
    ) -> dict[TaskType, ModelChoice]:
        """Make sure no task type is left without a model.

        Args:
            tasks: The task types and model choices read from the file.

        Returns:
            The same tasks, unchanged, if all task types are present.

        Raises:
            ValueError: If one or more task types are missing.
        """
        missing = [task_type.value for task_type in TaskType if task_type not in tasks]
        if missing:
            raise ValueError(f"no model chosen for task type(s): {', '.join(missing)}")
        return tasks


def load_models_config(path: Path) -> ModelsConfig:
    """Read and validate the models config file.

    This reads a small file once at startup, before the event loop runs, so it is not async.

    Args:
        path: Location of the YAML file, usually `config/models.yaml`.

    Returns:
        The validated models config.

    Raises:
        ModelsConfigError: If the file is missing, is not valid YAML, or has wrong content.
    """
    raw_data = read_yaml_file(path)
    return parse_models_config(raw_data, source=str(path))


def read_yaml_file(path: Path) -> object:
    """Read a YAML file into plain Python data.

    Args:
        path: Location of the YAML file.

    Returns:
        The parsed data, usually a dict.

    Raises:
        ModelsConfigError: If the file cannot be read or is not valid YAML.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ModelsConfigError(f"Models config file not found: {path}") from error
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ModelsConfigError(f"Models config file {path} is not valid YAML: {error}") from error


def parse_models_config(raw_data: object, source: str) -> ModelsConfig:
    """Check plain data against the models config schema.

    Args:
        raw_data: Data read from the YAML file.
        source: Where the data came from, used in error messages.

    Returns:
        The validated models config.

    Raises:
        ModelsConfigError: If the data does not match the expected shape.
    """
    try:
        return ModelsConfig.model_validate(raw_data)
    except ValidationError as error:
        raise ModelsConfigError(f"Models config {source} is invalid:\n{error}") from error
