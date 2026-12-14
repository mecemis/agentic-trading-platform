"""Embeddings: the Ollama client and the on-disk cache that keeps ablation reruns cheap."""

from __future__ import annotations

import json
from collections.abc import Sequence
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


class _WideEmbedder(BagOfWordsEmbedder):
    name = "wide-model"

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return np.ones((len(texts), 9)) / 3

    def embed_query(self, text: str) -> np.ndarray:
        return np.ones(9) / 3


def test_models_with_different_dimensions_can_share_a_cache_path(tmp_path: Path) -> None:
    path = tmp_path / "cache.npz"
    CachedEmbedder(BagOfWordsEmbedder(), path).embed_documents(["kill switch"])

    wide = CachedEmbedder(_WideEmbedder(), path).embed_documents(["kill switch"])
    narrow = CachedEmbedder(BagOfWordsEmbedder(), path).embed_documents(["kill switch"])

    assert (wide.shape, narrow.shape) == ((1, 9), (1, 6))


def test_a_failed_write_leaves_the_previous_cache_intact(tmp_path: Path) -> None:
    path = tmp_path / "cache.npz"
    inner = BagOfWordsEmbedder()
    CachedEmbedder(inner, path).embed_documents(["kill switch"])

    broken = CachedEmbedder(inner, path)
    with pytest.raises(ValueError):
        broken._store({"bad": np.ones(3)})  # a 3-d vector cannot stack with the 6-d ones

    reloaded = CachedEmbedder(BagOfWordsEmbedder(), path)
    reloaded.embed_documents(["kill switch"])
    assert reloaded._inner.document_calls == 0  # type: ignore[attr-defined]
