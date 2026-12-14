"""Dense embeddings: an Ollama client and a content-addressed on-disk cache.

Some embedding models are trained with task prefixes (nomic-embed-text expects
``search_query:`` and ``search_document:``); leaving them out quietly degrades
retrieval, so the client adds them per model family. Vectors are L2-normalised,
so a dot product is the cosine similarity.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
import numpy.typing as npt

Vector = npt.NDArray[np.float64]
Matrix = npt.NDArray[np.float64]

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_BATCH_SIZE = 32
DEFAULT_TIMEOUT_S = 120.0

# (query prefix, document prefix) by model family, i.e. the name before ':'.
_TASK_PREFIXES = {"nomic-embed-text": ("search_query: ", "search_document: ")}


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    def embed_documents(self, texts: Sequence[str]) -> Matrix: ...

    def embed_query(self, text: str) -> Vector: ...


class OllamaEmbedder:
    def __init__(
        self,
        model: str,
        *,
        base_url: str = DEFAULT_OLLAMA_URL,
        client: httpx.Client | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> None:
        self._model = model
        self._client = client or httpx.Client(base_url=base_url, timeout=DEFAULT_TIMEOUT_S)
        self._batch_size = batch_size
        self._query_prefix, self._document_prefix = _TASK_PREFIXES.get(model.split(":", 1)[0], ("", ""))

    @property
    def name(self) -> str:
        return self._model

    def embed_documents(self, texts: Sequence[str]) -> Matrix:
        prefixed = [f"{self._document_prefix}{text}" for text in texts]
        batches = [self._embed(prefixed[i : i + self._batch_size]) for i in range(0, len(prefixed), self._batch_size)]
        return np.vstack(batches) if batches else np.empty((0, 0))

    def embed_query(self, text: str) -> Vector:
        vector: Vector = self._embed([f"{self._query_prefix}{text}"])[0]
        return vector

    def _embed(self, inputs: list[str]) -> Matrix:
        response = self._client.post("/api/embed", json={"model": self._model, "input": inputs})
        response.raise_for_status()
        return _normalise(np.asarray(response.json()["embeddings"], dtype=float))


class CachedEmbedder:
    """Wraps an embedder; each (model, role, text) is embedded once and kept in an ``.npz`` file.

    Each model gets its own file next to ``path`` (``embeddings.npz`` becomes
    ``embeddings.<model>.npz``), because models differ in dimension.
    """

    def __init__(self, inner: Embedder, path: Path) -> None:
        self._inner = inner
        self._path = path.with_name(f"{path.stem}.{_SAFE_NAME.sub('-', inner.name)}{path.suffix}")
        self._vectors: dict[str, Vector] = {}
        if self._path.exists():
            with np.load(self._path) as data:
                self._vectors = dict(zip(data["keys"].tolist(), data["vectors"], strict=True))

    @property
    def name(self) -> str:
        return self._inner.name

    def embed_documents(self, texts: Sequence[str]) -> Matrix:
        keys = [self._key("document", text) for text in texts]
        missing = list(dict.fromkeys(text for key, text in zip(keys, texts, strict=True) if key not in self._vectors))
        if missing:
            fresh = self._inner.embed_documents(missing)
            self._store({self._key("document", t): v for t, v in zip(missing, fresh, strict=True)})
        return np.stack([self._vectors[key] for key in keys])

    def embed_query(self, text: str) -> Vector:
        key = self._key("query", text)
        if key not in self._vectors:
            self._store({key: self._inner.embed_query(text)})
        return self._vectors[key]

    def _key(self, role: str, text: str) -> str:
        return hashlib.sha256(f"{self._inner.name}\0{role}\0{text}".encode()).hexdigest()

    def _store(self, fresh: dict[str, Vector]) -> None:
        """Persist atomically: build the arrays first, write a temp file, then rename over the cache."""
        merged = {**self._vectors, **fresh}
        keys = list(merged)
        vectors = np.stack([merged[k] for k in keys])
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        with tmp.open("wb") as handle:
            np.savez(handle, keys=np.array(keys), vectors=vectors)
        os.replace(tmp, self._path)
        self._vectors = merged


def _normalise(matrix: Matrix) -> Matrix:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.where(norms == 0, 1, norms)
