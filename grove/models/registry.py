"""A lookup table of all provider adapters Grove knows about."""

from collections.abc import Mapping

from grove.models.adapters import ALL_ADAPTERS
from grove.models.adapters.base import ProviderAdapter
from grove.models.errors import DuplicateProviderError, UnknownProviderError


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
        A registry with OpenAI, Anthropic, Groq, Google, and Ollama registered.
    """
    registry = ProviderRegistry()
    for adapter in ALL_ADAPTERS:
        registry.register(adapter)
    return registry
