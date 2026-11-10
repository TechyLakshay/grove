"""Fake models shared by several test files, so tests never call a paid API."""

from langchain_core.embeddings import Embeddings

from grove.core.database import EMBEDDING_DIMENSIONS

# Keeps every vector non-zero; cosine similarity is undefined for an all-zero vector.
BASELINE_VALUE = 0.01


class KeywordEmbeddings(Embeddings):
    """Fake embeddings with one dimension per known word, so texts sharing words are similar."""

    def __init__(self, vocabulary: list[str], size: int = EMBEDDING_DIMENSIONS) -> None:
        """Use the given words as the meaningful dimensions."""
        self.vocabulary = vocabulary
        self.size = size

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed several texts."""
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        """Embed one text: 1.0 for each vocabulary word it contains."""
        vector = [0.0] * self.size
        vector[-1] = BASELINE_VALUE
        lowered = text.lower()
        for position, word in enumerate(self.vocabulary):
            if word in lowered:
                vector[position] = 1.0
        return vector
