"""Integration test: the advisor's retrieval index persisted in Postgres (migration 0003).

Proves that pgvector ranks chunks exactly like the in-memory dense retriever
the ablation measured, that full-text search keeps identifiers whole, that
re-saving an index replaces it, and that a vector of the wrong dimension is
refused before it reaches the database.

Run locally::

    make migrate
    uv run pytest -m integration tests/integration/test_rag_store_db.py
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import numpy as np
import pytest
from platform_rag.chunking import Chunk
from platform_rag.documents import SourceKind
from platform_rag.retrieval import DenseRetriever
from platform_rag.store import IndexKey, PgIndex, delete_index, find_index, save_index
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.integration

AXES = ("kill", "outbox", "risk")
KEY = IndexKey(snapshot="test-snapshot", chunking="structural-1500", embedding_model="axis-test", contextual=False)


class AxisEmbedder:
    name = "axis-test"

    def _vector(self, text: str) -> np.ndarray:
        vec = np.array([float(text.lower().count(axis)) for axis in AXES]) + 1e-3
        return vec / np.linalg.norm(vec)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return np.stack([self._vector(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._vector(text)


def _chunk(chunk_id: str, text: str) -> Chunk:
    return Chunk(chunk_id, (chunk_id,), SourceKind.DOCSTRING, "a.py", chunk_id, f"a.py | {chunk_id}", text, 1, 2)


CHUNKS = [
    _chunk("a.py::kill", "kill switch kill orders"),
    _chunk("a.py::outbox", "outbox dispatcher for OutboxDispatcher rows"),
    _chunk("a.py::risk", "risk limits and some kill"),
]


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(database_url)
    yield eng
    await delete_index(eng, KEY)
    await eng.dispose()


async def _saved(engine: AsyncEngine) -> PgIndex:
    embedder = AxisEmbedder()
    texts = [c.indexed_text(contextual=KEY.contextual) for c in CHUNKS]
    index_id = await save_index(engine, KEY, CHUNKS, embedder.embed_documents(texts))
    return PgIndex(engine, index_id)


async def test_pgvector_ranks_like_the_in_memory_dense_retriever(engine: AsyncEngine) -> None:
    index = await _saved(engine)
    embedder = AxisEmbedder()
    query = "kill risk"

    stored = await index.dense(embedder.embed_query(query), k=3)
    in_memory = DenseRetriever(CHUNKS, embedder, contextual=KEY.contextual).search(query, k=3)

    assert [h.chunk.chunk_id for h in stored] == [h.chunk.chunk_id for h in in_memory]
    assert stored[0].score == pytest.approx(in_memory[0].score, abs=1e-5)
    assert stored[0].chunk == in_memory[0].chunk


async def test_full_text_matches_a_whole_identifier(engine: AsyncEngine) -> None:
    index = await _saved(engine)

    hits = await index.lexical("what does OutboxDispatcher do?", k=3)

    assert [h.chunk.chunk_id for h in hits] == ["a.py::outbox"]


async def test_full_text_with_no_usable_terms_returns_nothing(engine: AsyncEngine) -> None:
    index = await _saved(engine)

    assert await index.lexical("what is the?", k=3) == []


async def test_saving_the_same_key_replaces_the_index(engine: AsyncEngine) -> None:
    first = await _saved(engine)
    second = await _saved(engine)

    assert await find_index(engine, KEY) == second.index_id != first.index_id
    assert len(await second.dense(AxisEmbedder().embed_query("kill"), k=10)) == len(CHUNKS)


async def test_vectors_must_match_the_chunks_and_share_one_dimension(engine: AsyncEngine) -> None:
    with pytest.raises(ValueError, match="one vector per chunk"):
        await save_index(engine, KEY, CHUNKS, np.ones((2, 3)))


async def test_a_chunk_with_no_lexical_tokens_is_still_stored(engine: AsyncEngine) -> None:
    chunks = [_chunk("a.py::blank", "the of and")]
    index_id = await save_index(
        engine, KEY, chunks, AxisEmbedder().embed_documents([c.indexed_text(contextual=False) for c in chunks])
    )

    assert len(await PgIndex(engine, index_id).dense(AxisEmbedder().embed_query("kill"), k=5)) == 1


async def test_build_index_pins_the_snapshot_and_records_the_model(engine: AsyncEngine, tmp_path: Path) -> None:
    import subprocess

    from platform_rag.indexer import build_index

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, text=True).stdout

    git("init", "-q")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (tmp_path / "gate.py").write_text('"""Kill switch gate."""\n')
    git("add", ".")
    git("commit", "-q", "-m", "feat: gate")
    head = git("rev-parse", "HEAD").strip()

    key, count = await build_index(engine, tmp_path, "HEAD", AxisEmbedder())

    try:
        assert (key.snapshot, key.embedding_model, key.contextual) == (head, "axis-test", True)
        assert count == 2  # the module docstring and the commit
        index = PgIndex(engine, await find_index(engine, key) or 0)
        found = {h.chunk.chunk_id for h in await index.lexical("gate", k=5)}
        assert found == {"gate.py~0", f"commit:{head[:12]}~0"}
    finally:
        await delete_index(engine, key)
