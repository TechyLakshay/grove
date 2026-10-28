"""Adapter for models hosted on Groq."""

from grove.models.adapters.base import ProviderAdapter

GROQ_ADAPTER = ProviderAdapter(
    name="groq",
    langchain_provider="groq",
    package_name="langchain-groq",
    api_key_env_var="GROQ_API_KEY",
    supports_embeddings=False,
)
