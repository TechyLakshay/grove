"""Adapter for Anthropic (Claude) models."""

from grove.models.adapters.base import ProviderAdapter

ANTHROPIC_ADAPTER = ProviderAdapter(
    name="anthropic",
    langchain_provider="anthropic",
    package_name="langchain-anthropic",
    api_key_env_var="ANTHROPIC_API_KEY",
    supports_embeddings=False,
)
