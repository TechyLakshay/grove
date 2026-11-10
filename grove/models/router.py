"""The ModelRouter: the one place the app gets LLM and embedding models from."""

from collections.abc import AsyncIterator, Mapping, Sequence

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel, ConfigDict

from grove.core.database import MessageRole
from grove.models.config import ModelsConfig, ProviderModel, TaskType, check_models_setup
from grove.models.providers import ProviderAdapter, ProviderRegistry

# A chat model, possibly wrapped with fallbacks. Either way it supports invoke, stream,
# and bind_tools.
ChatModel = Runnable[LanguageModelInput, BaseMessage]


class WrongTaskTypeError(Exception):
    """A task type was used with the wrong kind of model."""


class ChatTurn(BaseModel):
    """One message sent to a model, in Grove's own format (no LangChain types)."""

    model_config = ConfigDict(frozen=True)

    role: MessageRole
    content: str


class ModelRouter:
    """Gives each task type the model chosen for it in `config/models.yaml`."""

    def __init__(
        self,
        models_config: ModelsConfig,
        registry: ProviderRegistry,
        environment: Mapping[str, str],
    ) -> None:
        """Check the whole setup now, so a missing key stops Grove at startup."""
        check_models_setup(models_config, registry, environment)
        self._models_config = models_config
        self._registry = registry
        self._environment = environment
        self._chat_models: dict[TaskType, ChatModel] = {}
        self._embeddings: Embeddings | None = None

    def get_model(self, task_type: TaskType) -> ChatModel:
        """Return the chat model for a task type, building it on first use."""
        if task_type == TaskType.EMBEDDING:
            raise WrongTaskTypeError("The embedding task has no chat model. Use get_embeddings().")
        if task_type not in self._chat_models:
            self._chat_models[task_type] = self._build_task_model(task_type)
        return self._chat_models[task_type]

    async def stream_reply(
        self, task_type: TaskType, turns: Sequence[ChatTurn]
    ) -> AsyncIterator[str]:
        """Send a conversation to the task's model and yield the reply text piece by piece."""
        # LangChain accepts (role, text) pairs, so the rest of Grove never builds its messages.
        langchain_messages = [(turn.role.value, turn.content) for turn in turns]
        async for chunk in self.get_model(task_type).astream(langchain_messages):
            text = str(chunk.text)
            if text:
                yield text

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Turn texts into vectors for storing, one vector per text."""
        return await self.get_embeddings().aembed_documents(list(texts))

    async def embed_query(self, text: str) -> list[float]:
        """Turn a search query into a vector to compare with stored ones."""
        return await self.get_embeddings().aembed_query(text)

    def get_embeddings(self) -> Embeddings:
        """Return the embeddings model, building it on first use."""
        if self._embeddings is None:
            self._embeddings = self._build_embeddings()
        return self._embeddings

    def _build_task_model(self, task_type: TaskType) -> ChatModel:
        """Create the chat model for a task type, wrapped with its fallbacks if it has any."""
        choice = self._models_config.tasks[task_type]
        main_model = self._build_chat_model(choice)
        if not choice.fallbacks:
            return main_model
        fallback_models = [self._build_chat_model(fallback) for fallback in choice.fallbacks]
        return main_model.with_fallbacks(fallback_models)

    def _build_chat_model(self, provider_model: ProviderModel) -> BaseChatModel:
        """Create one chat model."""
        adapter = self._registry.get(provider_model.provider)
        return init_chat_model(
            provider_model.model,
            model_provider=adapter.langchain_provider,
            **self._credentials_for(adapter),
        )

    def _build_embeddings(self) -> Embeddings:
        """Create a new embeddings model."""
        choice = self._models_config.tasks[TaskType.EMBEDDING]
        adapter = self._registry.get(choice.provider)
        return init_embeddings(
            choice.model,
            provider=adapter.langchain_provider,
            **self._credentials_for(adapter),
        )

    def _credentials_for(self, adapter: ProviderAdapter) -> dict[str, str]:
        """Return `{"api_key": ...}` for providers that need one, else `{}`."""
        # Passed directly instead of via os.environ, so the router only uses what it was given.
        if adapter.api_key_env_var is None:
            return {}
        return {"api_key": self._environment.get(adapter.api_key_env_var, "")}
