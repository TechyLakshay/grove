"""The ModelRouter: the one place the app gets LLM and embedding models from."""

import json
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from typing import TypeVar

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel, ConfigDict, ValidationError

from grove.core.database import MessageRole
from grove.models.config import ModelsConfig, ProviderModel, TaskType, check_models_setup
from grove.models.providers import ProviderAdapter, ProviderRegistry

# A chat model, possibly wrapped with fallbacks. Either way it supports invoke, stream,
# and bind_tools.
ChatModel = Runnable[LanguageModelInput, BaseMessage]
OutputModel = TypeVar("OutputModel", bound=BaseModel)

MAX_STRUCTURED_ATTEMPTS = 3
JSON_INSTRUCTION = (
    "Reply with only one JSON object, no other text, matching this JSON schema:\n{schema}"
)
INVALID_JSON_FEEDBACK = "That reply was not valid. Fix it and reply with only the JSON object."
# Models often wrap JSON in ```json ... ``` even when told not to.
CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


class WrongTaskTypeError(Exception):
    """A task type was used with the wrong kind of model."""


class StructuredOutputError(Exception):
    """The model kept returning JSON that did not match the expected shape."""


class ChatTurn(BaseModel):
    """One message sent to a model, in Grove's own format (no LangChain types)."""

    model_config = ConfigDict(frozen=True)

    role: MessageRole
    content: str


# Changes a freshly built model, e.g. gives it tools, before fallbacks are added around it.
PrepareModel = Callable[[ProviderModel, BaseChatModel], ChatModel]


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
        self._json_models: dict[TaskType, ChatModel] = {}
        self._embeddings: Embeddings | None = None

    def get_model(self, task_type: TaskType) -> ChatModel:
        """Return the chat model for a task type, building it on first use."""
        if task_type == TaskType.EMBEDDING:
            raise WrongTaskTypeError("The embedding task has no chat model. Use get_embeddings().")
        if task_type not in self._chat_models:
            self._chat_models[task_type] = self._build_task_model(task_type)
        return self._chat_models[task_type]

    def get_model_with_tools(
        self, task_type: TaskType, tool_schemas: Sequence[dict[str, object]]
    ) -> ChatModel:
        """Return a new chat model for a task type that can call the given tools."""
        if task_type == TaskType.EMBEDDING:
            raise WrongTaskTypeError("The embedding task has no chat model.")
        # Tools are bound to each model before adding fallbacks: a model wrapped with
        # fallbacks cannot have tools bound to it afterwards.
        return self._build_task_model(
            task_type, lambda _, model: model.bind_tools(list(tool_schemas))
        )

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

    async def generate_structured(
        self,
        task_type: TaskType,
        turns: Sequence[ChatTurn],
        output_type: type[OutputModel],
        max_attempts: int = MAX_STRUCTURED_ATTEMPTS,
    ) -> OutputModel:
        """Ask the model for JSON matching `output_type`, retrying with the error if invalid."""
        schema = json.dumps(output_type.model_json_schema())
        messages = [("system", JSON_INSTRUCTION.format(schema=schema))]
        messages += [(turn.role.value, turn.content) for turn in turns]
        model = self._get_json_model(task_type)
        last_error = ""
        for _ in range(max_attempts):
            reply = await model.ainvoke(messages)
            reply_text = CODE_FENCE.sub("", str(reply.text).strip())
            try:
                return output_type.model_validate_json(reply_text)
            except ValidationError as error:
                last_error = str(error)
                # Showing the model its own mistake usually gets a valid reply next time.
                messages.append(("assistant", reply_text))
                messages.append(("user", f"{INVALID_JSON_FEEDBACK}\n{error}"))
        raise StructuredOutputError(
            f"The {task_type} model gave invalid JSON {max_attempts} times. "
            f"Last error: {last_error}"
        )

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

    def _get_json_model(self, task_type: TaskType) -> ChatModel:
        """The task's model, set to the provider's own JSON mode where there is one."""
        if task_type not in self._json_models:
            self._json_models[task_type] = self._build_task_model(task_type, self._use_json_mode)
        return self._json_models[task_type]

    def _use_json_mode(self, choice: ProviderModel, model: BaseChatModel) -> ChatModel:
        """The model with its provider's JSON mode switched on, if it has one."""
        json_mode = self._registry.get(choice.provider).json_mode
        return model.bind(**json_mode) if json_mode else model

    def _build_task_model(
        self, task_type: TaskType, prepare: PrepareModel = lambda _, model: model
    ) -> ChatModel:
        """Create a task's chat model with its fallbacks, each one passed through `prepare`."""
        choice = self._models_config.tasks[task_type]
        main_model, *fallback_models = [
            prepare(provider_model, self._build_chat_model(provider_model))
            for provider_model in (choice, *choice.fallbacks)
        ]
        return main_model.with_fallbacks(fallback_models) if fallback_models else main_model

    def _build_chat_model(self, provider_model: ProviderModel) -> BaseChatModel:
        """Create one chat model."""
        adapter = self._registry.get(provider_model.provider)
        return init_chat_model(
            provider_model.model,
            model_provider=adapter.langchain_provider,
            **provider_model.tuning(),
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
