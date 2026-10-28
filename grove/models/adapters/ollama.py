"""Adapter for local models served by Ollama."""

from grove.models.adapters.base import ProviderAdapter

OLLAMA_ADAPTER = ProviderAdapter(
    name="ollama",
    langchain_provider="ollama",
    package_name="langchain-ollama",
    # Ollama runs on the owner's machine, so it needs no API key.
    api_key_env_var=None,
    supports_embeddings=True,
)
