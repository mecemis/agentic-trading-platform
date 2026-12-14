"""Lexical, dense and hybrid retrievers over the same chunks."""

from __future__ import annotations

import pytest
from platform_rag.retrieval import DenseRetriever, HybridRetriever, LexicalRetriever
from rag_fakes import BagOfWordsEmbedder, chunk

pytestmark = pytest.mark.unit

CHUNKS = [
    chunk("kill", "kill switch halts every order"),
    chunk("outbox", "outbox event dispatcher"),
    chunk("risk", "risk limits per symbol"),
]


def test_lexical_matches_words_and_ignores_unrelated_chunks() -> None:
    hits = LexicalRetriever(CHUNKS, contextual=False).search("outbox dispatcher", k=3)

    assert [h.chunk.chunk_id for h in hits] == ["outbox"]


def test_contextual_lexical_also_matches_the_header() -> None:
    plain = LexicalRetriever(CHUNKS, contextual=False).search("a.py", k=3)
    contextual = LexicalRetriever(CHUNKS, contextual=True).search("a.py", k=3)

    assert plain == []
    assert len(contextual) == 3


def test_dense_finds_a_paraphrase_that_lexical_misses() -> None:
    query = "emergency stop"

    lexical = LexicalRetriever(CHUNKS, contextual=False).search(query, k=1)
    dense = DenseRetriever(CHUNKS, BagOfWordsEmbedder(), contextual=False).search(query, k=1)

    assert lexical == []
    assert dense[0].chunk.chunk_id == "kill"


def test_hybrid_fuses_both_rankings() -> None:
    embedder = BagOfWordsEmbedder()
    hybrid = HybridRetriever(
        [LexicalRetriever(CHUNKS, contextual=False), DenseRetriever(CHUNKS, embedder, contextual=False)]
    )

    hits = hybrid.search("emergency stop outbox", k=2)

    assert {h.chunk.chunk_id for h in hits} == {"kill", "outbox"}
    assert hybrid.name == "hybrid(lexical+dense)"
