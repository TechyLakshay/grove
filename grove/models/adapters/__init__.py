"""Provider adapters: one small file per LLM provider.

To add a provider, create a new adapter file next to these and add it to `ALL_ADAPTERS`.
"""

from grove.models.adapters.anthropic import ANTHROPIC_ADAPTER
from grove.models.adapters.base import ProviderAdapter
from grove.models.adapters.google import GOOGLE_ADAPTER
from grove.models.adapters.groq import GROQ_ADAPTER
from grove.models.adapters.ollama import OLLAMA_ADAPTER
from grove.models.adapters.openai import OPENAI_ADAPTER

ALL_ADAPTERS: list[ProviderAdapter] = [
    ANTHROPIC_ADAPTER,
    GOOGLE_ADAPTER,
    GROQ_ADAPTER,
    OLLAMA_ADAPTER,
    OPENAI_ADAPTER,
]
