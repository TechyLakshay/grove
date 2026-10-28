"""LLM providers Grove can use, and a registry to look them up by name.

To add a provider, add one `ProviderAdapter` to `ALL_ADAPTERS` at the bottom of this file.
"""

import importlib.util
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field


class UnknownProviderError(Exception):
    """Raised when a provider name is not in the registry."""


class DuplicateProviderError(Exception):
    """Raised when two adapters are registered with the same name."""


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


class ProviderRegistry:
    """Holds provider adapters and finds them by name."""

    def __init__(self) -> None:
        """Create an empty registry."""
        self._adapters: dict[str, ProviderAdapter] = {}

    def register(self, adapter: ProviderAdapter) -> None:
        """Add an adapter to the registry.

        Args:
            adapter: The provider adapter to add.

        Raises:
            DuplicateProviderError: If an adapter with the same name is already registered.
        """
        if adapter.name in self._adapters:
            raise DuplicateProviderError(f"Provider '{adapter.name}' is already registered.")
        self._adapters[adapter.name] = adapter

    def get(self, provider_name: str) -> ProviderAdapter:
        """Find an adapter by its name.

        Args:
            provider_name: The provider name, for example "openai".

        Returns:
            The matching adapter.

        Raises:
            UnknownProviderError: If no adapter has that name.
        """
        adapter = self._adapters.get(provider_name)
        if adapter is None:
            known_names = ", ".join(self.provider_names()) or "none"
            raise UnknownProviderError(
                f"Unknown provider '{provider_name}'. Known providers: {known_names}."
            )
        return adapter

    def provider_names(self) -> list[str]:
        """List the names of all registered providers.

        Returns:
            Provider names in alphabetical order.
        """
        return sorted(self._adapters)

    def enabled_provider_names(self, environment: Mapping[str, str]) -> list[str]:
        """List the providers that can be used, based on which API keys are set.

        Args:
            environment: Environment variables, usually `os.environ`.

        Returns:
            Names of enabled providers in alphabetical order.
        """
        return [
            name for name in self.provider_names() if self._adapters[name].is_enabled(environment)
        ]


def build_default_registry() -> ProviderRegistry:
    """Create a registry containing every built-in provider adapter.

    Returns:
        A registry with every adapter in `ALL_ADAPTERS` registered.
    """
    registry = ProviderRegistry()
    for adapter in ALL_ADAPTERS:
        registry.register(adapter)
    return registry


ALL_ADAPTERS: list[ProviderAdapter] = [
    ProviderAdapter(
        name="anthropic",
        langchain_provider="anthropic",
        package_name="langchain-anthropic",
        api_key_env_var="ANTHROPIC_API_KEY",
        supports_embeddings=False,
    ),
    ProviderAdapter(
        name="google",
        # Gemini API, not Vertex AI.
        langchain_provider="google_genai",
        package_name="langchain-google-genai",
        api_key_env_var="GOOGLE_API_KEY",
        supports_embeddings=True,
    ),
    ProviderAdapter(
        name="groq",
        langchain_provider="groq",
        package_name="langchain-groq",
        api_key_env_var="GROQ_API_KEY",
        supports_embeddings=False,
    ),
    ProviderAdapter(
        name="ollama",
        langchain_provider="ollama",
        package_name="langchain-ollama",
        # Ollama runs on the owner's machine, so it needs no API key.
        api_key_env_var=None,
        supports_embeddings=True,
    ),
    ProviderAdapter(
        name="openai",
        langchain_provider="openai",
        package_name="langchain-openai",
        api_key_env_var="OPENAI_API_KEY",
        supports_embeddings=True,
    ),
]
