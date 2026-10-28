"""The shape every provider adapter follows."""

import importlib.util
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field


class ModelPrice(BaseModel):
    """What one model costs, in US dollars per million tokens."""

    model_config = ConfigDict(frozen=True)

    input_dollars_per_million_tokens: float = Field(ge=0)
    output_dollars_per_million_tokens: float = Field(ge=0)


class ProviderAdapter(BaseModel):
    """Everything Grove needs to know about one LLM provider.

    An adapter is plain data. The ModelRouter uses it to build models, so the rest of the
    app never imports a provider package directly.

    Attributes:
        name: Grove's name for the provider, used in `config/models.yaml` (e.g. "google").
        langchain_provider: The name LangChain's `init_chat_model` expects (e.g. "google_genai").
        package_name: The pip package that adds this provider to LangChain.
        api_key_env_var: The environment variable holding the API key, or None if the
            provider needs no key (e.g. a local Ollama server).
        supports_embeddings: Whether the provider can create embeddings.
        prices: Prices per model name. Models not listed here are treated as free.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    langchain_provider: str
    package_name: str
    api_key_env_var: str | None
    supports_embeddings: bool
    prices: dict[str, ModelPrice] = Field(default_factory=dict)

    def is_enabled(self, environment: Mapping[str, str]) -> bool:
        """Check whether this provider can be used with the given environment.

        Args:
            environment: Environment variables, usually `os.environ`.

        Returns:
            True if the provider needs no API key, or if its API key is set and not empty.
        """
        if self.api_key_env_var is None:
            return True
        api_key = environment.get(self.api_key_env_var, "")
        return api_key.strip() != ""

    def is_package_installed(self) -> bool:
        """Check whether this provider's LangChain package is installed.

        Returns:
            True if the package can be imported.
        """
        module_name = self.package_name.replace("-", "_")
        return importlib.util.find_spec(module_name) is not None

    def price_for(self, model_name: str) -> ModelPrice | None:
        """Look up the price of one model.

        Args:
            model_name: The model name as written in `config/models.yaml`.

        Returns:
            The model's price, or None if no price is known for it.
        """
        return self.prices.get(model_name)
