"""Retrievers over a fixed list of chunks: lexical (BM25), dense (cosine) and hybrid (RRF).

``contextual`` decides whether the chunk's header (path, unit title, module
summary) is indexed with its text, which is one of the ablation's arms.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from platform_rag.bm25 import BM25Index
from platform_rag.chunking import Chunk
from platform_rag.embeddings import Embedder
from platform_rag.fusion import DEFAULT_RRF_K, reciprocal_rank_fusion
from platform_rag.tokenize import tokenize

DEFAULT_FUSION_DEPTH = 50


@dataclass(frozen=True, slots=True)
class Hit:
    chunk: Chunk
    score: float


class Retriever(Protocol):
    @property
    def name(self) -> str: ...

    def search(self, query: str, k: int) -> list[Hit]: ...


class LexicalRetriever:
    name = "lexical"

    def __init__(self, chunks: Sequence[Chunk], *, contextual: bool) -> None:
        self._chunks = list(chunks)
        self._index = BM25Index([tokenize(c.indexed_text(contextual=contextual)) for c in self._chunks])

    def search(self, query: str, k: int) -> list[Hit]:
        return [Hit(self._chunks[i], score) for i, score in self._index.search(tokenize(query), k)]


class DenseRetriever:
    name = "dense"

    def __init__(self, chunks: Sequence[Chunk], embedder: Embedder, *, contextual: bool) -> None:
        self._chunks = list(chunks)
        self._embedder = embedder
        self._matrix = embedder.embed_documents([c.indexed_text(contextual=contextual) for c in self._chunks])

    def search(self, query: str, k: int) -> list[Hit]:
        scores = self._matrix @ self._embedder.embed_query(query)
        top = np.argsort(-scores, kind="stable")[:k]
        return [Hit(self._chunks[i], float(scores[i])) for i in top]


class HybridRetriever:
    """Parallel ensemble: each retriever ranks ``depth`` candidates, RRF fuses the rankings."""

    def __init__(
        self, retrievers: Sequence[Retriever], *, depth: int = DEFAULT_FUSION_DEPTH, rrf_k: int = DEFAULT_RRF_K
    ) -> None:
        self._retrievers = list(retrievers)
        self._depth = depth
        self._rrf_k = rrf_k

    @property
    def name(self) -> str:
        return f"hybrid({'+'.join(r.name for r in self._retrievers)})"

    def search(self, query: str, k: int) -> list[Hit]:
        by_id: dict[str, Chunk] = {}
        rankings: list[list[str]] = []
        for retriever in self._retrievers:
            hits = retriever.search(query, self._depth)
            by_id.update({h.chunk.chunk_id: h.chunk for h in hits})
            rankings.append([h.chunk.chunk_id for h in hits])
        fused = reciprocal_rank_fusion(rankings, k=self._rrf_k)[:k]
        return [Hit(by_id[chunk_id], score) for chunk_id, score in fused]
