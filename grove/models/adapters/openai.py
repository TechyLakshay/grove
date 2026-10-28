"""Adapter for OpenAI models."""

from grove.models.adapters.base import ProviderAdapter

OPENAI_ADAPTER = ProviderAdapter(
    name="openai",
    langchain_provider="openai",
    package_name="langchain-openai",
    api_key_env_var="OPENAI_API_KEY",
    supports_embeddings=True,
)
