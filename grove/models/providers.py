"""LLM providers Grove can use, and a registry to look them up by name.

To add a provider, add one `ProviderAdapter` to `ALL_ADAPTERS` at the bottom of this file.
"""

import importlib.util
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field


class UnknownProviderError(Exception):
    """A provider name is not in the registry."""


class DuplicateProviderError(Exception):
    """Two adapters were registered with the same name."""


class ModelPrice(BaseModel):
    """What one model costs, in US dollars per million tokens."""

    model_config = ConfigDict(frozen=True)

    input_dollars_per_million_tokens: float = Field(ge=0)
    output_dollars_per_million_tokens: float = Field(ge=0)


# The option OpenAI introduced and several providers copied.
JSON_OBJECT_MODE: dict[str, object] = {"response_format": {"type": "json_object"}}


class ProviderAdapter(BaseModel):
    """Everything Grove needs to know about one LLM provider."""

    model_config = ConfigDict(frozen=True)

    # Grove's name, used in config/models.yaml, e.g. "google".
    name: str
    # The name LangChain's init_chat_model expects, e.g. "google_genai".
    langchain_provider: str
    package_name: str
    # None means no key is needed, e.g. a local Ollama server.
    api_key_env_var: str | None
    supports_embeddings: bool
    # Call options that make the provider itself guarantee valid JSON. Empty: only the prompt
    # asks for JSON, and small models then sometimes forget a quote mark.
    json_mode: dict[str, object] = Field(default_factory=dict)
    # Models not listed here are treated as free.
    prices: dict[str, ModelPrice] = Field(default_factory=dict)

    def is_enabled(self, environment: Mapping[str, str]) -> bool:
        """True if this provider needs no key, or its key is set."""
        if self.api_key_env_var is None:
            return True
        return environment.get(self.api_key_env_var, "").strip() != ""

    def is_package_installed(self) -> bool:
        """True if this provider's LangChain package can be imported."""
        module_name = self.package_name.replace("-", "_")
        return importlib.util.find_spec(module_name) is not None


class ProviderRegistry:
    """Holds provider adapters and finds them by name."""

    def __init__(self) -> None:
        """Start with no adapters."""
        self._adapters: dict[str, ProviderAdapter] = {}

    def register(self, adapter: ProviderAdapter) -> None:
        """Add an adapter. Names must be unique."""
        if adapter.name in self._adapters:
            raise DuplicateProviderError(f"Provider '{adapter.name}' is already registered.")
        self._adapters[adapter.name] = adapter

    def get(self, provider_name: str) -> ProviderAdapter:
        """Find an adapter by name, or explain which names exist."""
        adapter = self._adapters.get(provider_name)
        if adapter is None:
            known_names = ", ".join(self.provider_names()) or "none"
            raise UnknownProviderError(
                f"Unknown provider '{provider_name}'. Known providers: {known_names}."
            )
        return adapter

    def provider_names(self) -> list[str]:
        """All registered provider names, sorted."""
        return sorted(self._adapters)


def build_default_registry() -> ProviderRegistry:
    """Create a registry with every built-in provider."""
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
        json_mode=JSON_OBJECT_MODE,
    ),
    ProviderAdapter(
        # NVIDIA's hosted models at build.nvidia.com (key starts with "nvapi-").
        name="nvidia",
        langchain_provider="nvidia",
        package_name="langchain-nvidia-ai-endpoints",
        api_key_env_var="NVIDIA_API_KEY",
        supports_embeddings=False,
        json_mode=JSON_OBJECT_MODE,
    ),
    ProviderAdapter(
        name="ollama",
        langchain_provider="ollama",
        package_name="langchain-ollama",
        api_key_env_var=None,
        supports_embeddings=True,
    ),
    ProviderAdapter(
        name="openai",
        langchain_provider="openai",
        package_name="langchain-openai",
        api_key_env_var="OPENAI_API_KEY",
        supports_embeddings=True,
        json_mode=JSON_OBJECT_MODE,
    ),
]
