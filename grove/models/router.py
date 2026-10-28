"""The ModelRouter: the one place the app gets LLM and embedding models from."""

from collections.abc import Mapping

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from grove.models.adapters.base import ProviderAdapter
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.errors import WrongTaskTypeError
from grove.models.registry import ProviderRegistry
from grove.models.validation import check_models_setup


class ModelRouter:
    """Gives each task type the model chosen for it in `config/models.yaml`.

    The whole setup is checked when the router is created, so a missing API key or package
    stops Grove at startup instead of failing later. Models are built on first use and reused.
    """

    def __init__(
        self,
        models_config: ModelsConfig,
        registry: ProviderRegistry,
        environment: Mapping[str, str],
    ) -> None:
        """Create a router.

        Args:
            models_config: Which provider and model to use for each task type.
            registry: The provider adapters Grove knows about.
            environment: Environment variables holding the provider API keys.

        Raises:
            ModelsSetupError: If any configured provider cannot be used.
        """
        check_models_setup(models_config, registry, environment)
        self._models_config = models_config
        self._registry = registry
        self._environment = environment
        self._chat_models: dict[TaskType, BaseChatModel] = {}
        self._embeddings: Embeddings | None = None

    def get_model(self, task_type: TaskType) -> BaseChatModel:
        """Get the chat model for a task type.

        Args:
            task_type: The kind of work, for example `TaskType.CHAT`.

        Returns:
            A LangChain chat model.

        Raises:
            WrongTaskTypeError: If asked for the embedding task, which is not a chat model.
        """
        if task_type == TaskType.EMBEDDING:
            raise WrongTaskTypeError("The embedding task has no chat model. Use get_embeddings().")
        if task_type not in self._chat_models:
            self._chat_models[task_type] = self._build_chat_model(task_type)
        return self._chat_models[task_type]

    def get_embeddings(self) -> Embeddings:
        """Get the embeddings model used to turn text into vectors.

        Returns:
            A LangChain embeddings model.
        """
        if self._embeddings is None:
            self._embeddings = self._build_embeddings()
        return self._embeddings

    def _build_chat_model(self, task_type: TaskType) -> BaseChatModel:
        """Create the chat model configured for a task type.

        Args:
            task_type: The task type to build a model for.

        Returns:
            A new LangChain chat model.
        """
        choice = self._models_config.tasks[task_type]
        adapter = self._registry.get(choice.provider)
        return init_chat_model(
            choice.model,
            model_provider=adapter.langchain_provider,
            **self._credentials_for(adapter),
        )

    def _build_embeddings(self) -> Embeddings:
        """Create the embeddings model configured for the embedding task.

        Returns:
            A new LangChain embeddings model.
        """
        choice: ModelChoice = self._models_config.tasks[TaskType.EMBEDDING]
        adapter = self._registry.get(choice.provider)
        return init_embeddings(
            choice.model,
            provider=adapter.langchain_provider,
            **self._credentials_for(adapter),
        )

    def _credentials_for(self, adapter: ProviderAdapter) -> dict[str, str]:
        """Collect the API key to pass to a provider.

        Keys are passed directly instead of through `os.environ`, so the router only uses the
        environment it was given.

        Args:
            adapter: The provider that needs credentials.

        Returns:
            `{"api_key": ...}` for providers that need a key, or an empty dict otherwise.
        """
        if adapter.api_key_env_var is None:
            return {}
        return {"api_key": self._environment.get(adapter.api_key_env_var, "")}
