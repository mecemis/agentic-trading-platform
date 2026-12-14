"""Test doubles shared by the retrieval tests."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from platform_rag.chunking import Chunk
from platform_rag.documents import SourceKind

VOCAB = ("kill", "switch", "halt", "outbox", "event", "risk")
SYNONYMS = {"stop": "halt", "emergency": "kill"}


class BagOfWordsEmbedder:
    """Deterministic 'semantic' embedder: synonyms map onto the same axis."""

    name = "fake-bow"

    def __init__(self) -> None:
        self.document_calls = 0
        self.query_calls = 0

    def _vector(self, text: str) -> np.ndarray:
        words = [SYNONYMS.get(w, w) for w in text.lower().split()]
        vec = np.array([float(words.count(v)) for v in VOCAB]) + 1e-6
        return vec / np.linalg.norm(vec)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        self.document_calls += 1
        return np.stack([self._vector(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        self.query_calls += 1
        return self._vector(text)


def chunk(chunk_id: str, text: str) -> Chunk:
    return Chunk(chunk_id, (chunk_id,), SourceKind.DOCSTRING, "a.py", chunk_id, f"a.py | {chunk_id}", text, 1, 2)
