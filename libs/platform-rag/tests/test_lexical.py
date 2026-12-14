"""Lexical retrieval: identifier-aware tokens and Okapi BM25."""

from __future__ import annotations

import pytest
from platform_rag.bm25 import BM25Index
from platform_rag.tokenize import tokenize

pytestmark = pytest.mark.unit


def test_identifiers_are_kept_whole_and_split_into_their_words() -> None:
    tokens = tokenize("Set API_GATEWAY_OPERATOR_NAME in LangChainClient.")

    assert "api_gateway_operator_name" in tokens
    assert {"api", "gateway", "operator", "name"} <= set(tokens)
    assert {"langchainclient", "lang", "chain", "client"} <= set(tokens)
    assert "in" not in tokens


def test_turkish_letters_survive_tokenization() -> None:
    assert tokenize("Öldürme anahtarı açık mı?") == ["öldürme", "anahtarı", "açık"]


def test_bm25_ranks_the_document_with_the_rare_term_first() -> None:
    corpus = [["kill", "switch", "risk"], ["risk", "limit", "risk"], ["outbox", "dispatcher"]]
    index = BM25Index(corpus)

    hits = index.search(["kill", "risk"], k=3)

    assert [i for i, _ in hits][0] == 0
    assert 2 not in [i for i, _ in hits]


def test_bm25_returns_nothing_for_unknown_terms() -> None:
    assert BM25Index([["a"], ["b"]]).search(["zzz"], k=5) == []


def test_bm25_penalises_long_documents_for_the_same_term_frequency() -> None:
    index = BM25Index([["gate"], ["gate", "x", "y", "z", "w", "v"]])

    hits = index.search(["gate"], k=2)

    assert [i for i, _ in hits] == [0, 1]
    assert hits[0][1] > hits[1][1]
