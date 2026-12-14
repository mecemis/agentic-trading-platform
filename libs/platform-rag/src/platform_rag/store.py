"""The retrieval index in Postgres: pgvector for dense search, a tsvector for full text.

One row in ``rag.indexes`` per build (snapshot, chunking, model, contextual);
saving the same key again replaces that build in one transaction, so a reader
never sees half an index. Dense search ranks by cosine distance (``<=>``) and
returns ``1 - distance``, the same score the in-memory retriever computes.
Full text matches the retrieval tokenizer's own lexemes; ``ts_rank`` is a
plain term-frequency rank, not BM25, which the ablation keeps in memory.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_rag.chunking import Chunk, ChunkingConfig
from platform_rag.documents import SourceKind
from platform_rag.embeddings import Matrix, Vector
from platform_rag.retrieval import Hit
from platform_rag.tokenize import tokenize

_KEY_FILTER = "snapshot = :snapshot AND chunking = :chunking AND embedding_model = :model AND contextual = :contextual"
_COLUMNS = "chunk_id, doc_ids, kind, path, title, header, body, start_line, end_line"


@dataclass(frozen=True, slots=True)
class IndexKey:
    snapshot: str
    chunking: str
    embedding_model: str
    contextual: bool

    def params(self) -> dict[str, object]:
        return {
            "snapshot": self.snapshot,
            "chunking": self.chunking,
            "model": self.embedding_model,
            "contextual": self.contextual,
        }


def chunking_label(config: ChunkingConfig) -> str:
    if config.strategy == "fixed":
        return f"fixed-{config.max_chars}-{config.overlap_chars}"
    return f"structural-{config.max_chars}"


async def save_index(engine: AsyncEngine, key: IndexKey, chunks: Sequence[Chunk], vectors: Matrix) -> int:
    """Replace the build named by ``key`` with ``chunks`` and their ``vectors``; returns its id."""
    if len(chunks) != len(vectors):
        raise ValueError("save_index needs exactly one vector per chunk")
    matrix = np.asarray(vectors, dtype=float)
    if matrix.ndim != 2 or matrix.shape[1] == 0:
        raise ValueError("vectors must be a non-empty 2-D matrix with one dimension for the whole index")
    async with engine.begin() as conn:
        await conn.execute(text(f"DELETE FROM rag.indexes WHERE {_KEY_FILTER}"), key.params())
        index_id = int(
            await conn.scalar(
                text(
                    "INSERT INTO rag.indexes (snapshot, chunking, embedding_model, dimensions, contextual) "
                    "VALUES (:snapshot, :chunking, :model, :dimensions, :contextual) RETURNING index_id"
                ),
                {**key.params(), "dimensions": matrix.shape[1]},
            )
        )
        if chunks:
            await conn.execute(
                text(
                    f"INSERT INTO rag.chunks (index_id, {_COLUMNS}, lexemes, embedding) VALUES "
                    "(:index_id, :chunk_id, :doc_ids, :kind, :path, :title, :header, :body, :start_line, :end_line, "
                    "array_to_tsvector(CAST(:lexemes AS text[])), CAST(:embedding AS vector))"
                ),
                [_row(index_id, chunk, vector, key.contextual) for chunk, vector in zip(chunks, matrix, strict=True)],
            )
    return index_id


def _row(index_id: int, chunk: Chunk, vector: Vector, contextual: bool) -> dict[str, object]:
    return {
        "index_id": index_id,
        "chunk_id": chunk.chunk_id,
        "doc_ids": list(chunk.doc_ids),
        "kind": chunk.kind.value,
        "path": chunk.path,
        "title": chunk.title,
        "header": chunk.header,
        "body": chunk.text,
        "start_line": chunk.start_line,
        "end_line": chunk.end_line,
        "lexemes": sorted(set(tokenize(chunk.indexed_text(contextual=contextual)))),
        "embedding": _literal(vector),
    }


async def find_index(engine: AsyncEngine, key: IndexKey) -> int | None:
    async with engine.connect() as conn:
        found = await conn.scalar(text(f"SELECT index_id FROM rag.indexes WHERE {_KEY_FILTER}"), key.params())
    return int(found) if found is not None else None


async def delete_index(engine: AsyncEngine, key: IndexKey) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(f"DELETE FROM rag.indexes WHERE {_KEY_FILTER}"), key.params())


class PgIndex:
    """Search one saved build."""

    def __init__(self, engine: AsyncEngine, index_id: int) -> None:
        self._engine = engine
        self.index_id = index_id

    async def dense(self, query: Vector, k: int) -> list[Hit]:
        sql = text(
            f"SELECT {_COLUMNS}, 1 - (embedding <=> CAST(:query AS vector)) AS score FROM rag.chunks "
            "WHERE index_id = :index_id ORDER BY embedding <=> CAST(:query AS vector), chunk_id LIMIT :k"
        )
        return await self._hits(sql, {"query": _literal(query), "index_id": self.index_id, "k": k})

    async def lexical(self, query: str, k: int) -> list[Hit]:
        terms = sorted(set(tokenize(query)))
        if not terms:
            return []
        tsquery = " | ".join(f"'{term}'" for term in terms)  # tokens are \w+, so they need no escaping
        sql = text(
            f"SELECT {_COLUMNS}, ts_rank(lexemes, CAST(:q AS tsquery)) AS score FROM rag.chunks "
            "WHERE index_id = :index_id AND lexemes @@ CAST(:q AS tsquery) ORDER BY score DESC, chunk_id LIMIT :k"
        )
        return await self._hits(sql, {"q": tsquery, "index_id": self.index_id, "k": k})

    async def _hits(self, sql: object, params: dict[str, object]) -> list[Hit]:
        async with self._engine.connect() as conn:
            rows = (await conn.execute(sql, params)).mappings().all()  # type: ignore[call-overload]
        return [Hit(_chunk(row), float(row["score"])) for row in rows]


def _chunk(row: object) -> Chunk:
    r = dict(row)  # type: ignore[call-overload]
    return Chunk(
        chunk_id=r["chunk_id"],
        doc_ids=tuple(r["doc_ids"]),
        kind=SourceKind(r["kind"]),
        path=r["path"],
        title=r["title"],
        header=r["header"],
        text=r["body"],
        start_line=r["start_line"],
        end_line=r["end_line"],
    )


def _literal(vector: Vector) -> str:
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"
