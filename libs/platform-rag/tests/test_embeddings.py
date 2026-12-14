"""Embeddings: the Ollama client and the on-disk cache that keeps ablation reruns cheap."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import numpy as np
import pytest
from platform_rag.embeddings import CachedEmbedder, OllamaEmbedder
from rag_fakes import BagOfWordsEmbedder

pytestmark = pytest.mark.unit


def _ollama(seen: list[dict[str, object]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0] for _ in body["input"]]})

    return httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handler))


def test_ollama_adds_the_model_task_prefixes_and_normalises() -> None:
    seen: list[dict[str, object]] = []
    embedder = OllamaEmbedder("nomic-embed-text:latest", client=_ollama(seen), batch_size=2)

    docs = embedder.embed_documents(["a", "b", "c"])
    query = embedder.embed_query("q")

    assert [body["input"] for body in seen] == [
        ["search_document: a", "search_document: b"],
        ["search_document: c"],
        ["search_query: q"],
    ]
    assert docs.shape == (3, 2)
    np.testing.assert_allclose(query, [0.6, 0.8])


def test_ollama_models_without_known_prefixes_get_raw_text() -> None:
    seen: list[dict[str, object]] = []

    OllamaEmbedder("bge-m3", client=_ollama(seen)).embed_query("q")

    assert seen[0]["input"] == ["q"]


def test_cache_embeds_each_text_once_across_instances(tmp_path: Path) -> None:
    inner = BagOfWordsEmbedder()
    path = tmp_path / "cache.npz"

    first = CachedEmbedder(inner, path).embed_documents(["kill switch", "outbox event"])
    again = CachedEmbedder(inner, path).embed_documents(["outbox event", "kill switch"])

    assert inner.document_calls == 1
    np.testing.assert_allclose(again[1], first[0])


def test_cache_embeds_only_the_missing_texts(tmp_path: Path) -> None:
    inner = BagOfWordsEmbedder()
    cache = CachedEmbedder(inner, tmp_path / "cache.npz")
    cache.embed_documents(["kill switch"])

    result = cache.embed_documents(["kill switch", "risk"])

    assert inner.document_calls == 2
    assert result.shape[0] == 2


def test_cache_keys_include_the_model_name(tmp_path: Path) -> None:
    path = tmp_path / "cache.npz"
    CachedEmbedder(BagOfWordsEmbedder(), path).embed_query("risk")

    other = BagOfWordsEmbedder()
    other.name = "another-model"
    CachedEmbedder(other, path).embed_query("risk")

    assert other.query_calls == 1
