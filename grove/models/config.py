"""Loading `config/models.yaml` and checking at startup that it can actually be used."""

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from grove.models.providers import ProviderRegistry, UnknownProviderError


class ModelsConfigError(Exception):
    """`config/models.yaml` is missing or has invalid content."""


class ModelsSetupError(Exception):
    """A configured provider is missing its key, its package, or a needed feature."""


class TaskType(StrEnum):
    """Kinds of work Grove sends to a model. Each can use a different model."""

    CHAT = "chat"
    PLANNING = "planning"
    EXTRACTION = "extraction"
    EMBEDDING = "embedding"


class ProviderModel(BaseModel):
    """One model at one provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    # Optional tuning. Left out = the provider's own default.
    # reasoning_effort: "low" makes reasoning models (gpt-oss, o-series) think less, so
    # they answer much faster; not every provider accepts it.
    reasoning_effort: str | None = None
    # A short timeout with few retries lets a fallback take over fast, instead of the
    # client quietly waiting out a rate limit for 30 seconds.
    timeout_seconds: float | None = Field(default=None, gt=0)
    max_retries: int | None = Field(default=None, ge=0)

    def tuning(self) -> dict[str, str | float | int]:
        """The optional settings that were given, named as LangChain's chat models expect."""
        settings = {
            "reasoning_effort": self.reasoning_effort,
            "timeout": self.timeout_seconds,
            "max_retries": self.max_retries,
        }
        return {name: value for name, value in settings.items() if value is not None}


class ModelChoice(ProviderModel):
    """The model chosen for one task type, plus backups tried in order if it fails."""

    fallbacks: tuple[ProviderModel, ...] = ()

    def all_models(self) -> tuple[ProviderModel, ...]:
        """The main model followed by its fallbacks."""
        return (self, *self.fallbacks)


class ModelsConfig(BaseModel):
    """The whole `models.yaml` file: one model choice per task type."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tasks: dict[TaskType, ModelChoice]

    @field_validator("tasks")
    @classmethod
    def check_every_task_type_is_set(
        cls, tasks: dict[TaskType, ModelChoice]
    ) -> dict[TaskType, ModelChoice]:
        """Fail if any task type has no model."""
        missing = [task_type.value for task_type in TaskType if task_type not in tasks]
        if missing:
            raise ValueError(f"no model chosen for task type(s): {', '.join(missing)}")
        return tasks

    @field_validator("tasks")
    @classmethod
    def check_embedding_has_no_fallbacks(
        cls, tasks: dict[TaskType, ModelChoice]
    ) -> dict[TaskType, ModelChoice]:
        """Fail if the embedding task has fallbacks."""
        # Vectors from different embedding models cannot be compared, so silently switching
        # models would corrupt memory search.
        embedding_choice = tasks.get(TaskType.EMBEDDING)
        if embedding_choice is not None and embedding_choice.fallbacks:
            raise ValueError("the embedding task cannot have fallbacks")
        return tasks


def load_models_config(path: Path) -> ModelsConfig:
    """Read and validate the models config file."""
    # Read once at startup, before the event loop runs, so this does not need to be async.
    try:
        raw_data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ModelsConfigError(f"Models config file not found: {path}") from error
    except yaml.YAMLError as error:
        raise ModelsConfigError(f"Models config file {path} is not valid YAML: {error}") from error

    try:
        return ModelsConfig.model_validate(raw_data)
    except ValidationError as error:
        raise ModelsConfigError(f"Models config {path} is invalid:\n{error}") from error


def check_models_setup(
    models_config: ModelsConfig,
    registry: ProviderRegistry,
    environment: Mapping[str, str],
) -> None:
    """Check every task's provider up front and report all problems in one error."""
    problems: list[str] = []
    for task_type, choice in models_config.tasks.items():
        for provider_model in choice.all_models():
            problems.extend(find_model_problems(task_type, provider_model, registry, environment))
    if problems:
        # A fallback can use the same provider as the main model; report each problem once.
        unique_problems = dict.fromkeys(problems)
        problem_lines = "\n".join(f"- {problem}" for problem in unique_problems)
        raise ModelsSetupError(f"The models config cannot be used:\n{problem_lines}")


def find_model_problems(
    task_type: TaskType,
    provider_model: ProviderModel,
    registry: ProviderRegistry,
    environment: Mapping[str, str],
) -> list[str]:
    """List what stops one task from using one model (empty list means it's fine)."""
    try:
        adapter = registry.get(provider_model.provider)
    except UnknownProviderError as error:
        return [f"Task '{task_type}': {error}"]

    problems: list[str] = []
    if not adapter.is_enabled(environment):
        problems.append(
            f"Task '{task_type}' uses provider '{adapter.name}', "
            f"but {adapter.api_key_env_var} is not set. Add it to .env."
        )
    if not adapter.is_package_installed():
        problems.append(
            f"Task '{task_type}' uses provider '{adapter.name}', but the package "
            f"'{adapter.package_name}' is not installed. Run: uv sync --extra {adapter.name}"
        )
    if task_type == TaskType.EMBEDDING and not adapter.supports_embeddings:
        problems.append(
            f"Task 'embedding' uses provider '{adapter.name}', which does not offer embeddings."
        )
    return problems
