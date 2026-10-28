"""Adapter for Google Gemini models (through the Gemini API, not Vertex AI)."""

from grove.models.adapters.base import ProviderAdapter

GOOGLE_ADAPTER = ProviderAdapter(
    name="google",
    langchain_provider="google_genai",
    package_name="langchain-google-genai",
    api_key_env_var="GOOGLE_API_KEY",
    supports_embeddings=True,
)
