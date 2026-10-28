"""Startup checks that the models config can actually be used."""

from collections.abc import Mapping

from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.errors import ModelsSetupError, UnknownProviderError
from grove.models.registry import ProviderRegistry


def check_models_setup(
    models_config: ModelsConfig,
    registry: ProviderRegistry,
    environment: Mapping[str, str],
) -> None:
    """Check every task's provider before any model is used, and report all problems at once.

    Args:
        models_config: Which provider and model each task type uses.
        registry: The provider adapters Grove knows about.
        environment: Environment variables holding the provider API keys.

    Raises:
        ModelsSetupError: If any task's provider is unknown, has no API key, is not
            installed, or cannot do what the task needs.
    """
    problems: list[str] = []
    for task_type, choice in models_config.tasks.items():
        problems.extend(find_task_problems(task_type, choice, registry, environment))
    if problems:
        problem_lines = "\n".join(f"- {problem}" for problem in problems)
        raise ModelsSetupError(f"The models config cannot be used:\n{problem_lines}")


def find_task_problems(
    task_type: TaskType,
    choice: ModelChoice,
    registry: ProviderRegistry,
    environment: Mapping[str, str],
) -> list[str]:
    """Find everything that stops one task type from using its chosen provider.

    Args:
        task_type: The task type being checked.
        choice: The provider and model chosen for it.
        registry: The provider adapters Grove knows about.
        environment: Environment variables holding the provider API keys.

    Returns:
        A plain-English description of each problem. Empty if there are none.
    """
    try:
        adapter = registry.get(choice.provider)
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
