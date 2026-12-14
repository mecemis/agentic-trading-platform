"""Build the persisted retrieval index from a git revision.

Run::

    uv run rag-index --rev HEAD

Reads ``PLATFORM_DATABASE_URL`` (or ``DATABASE_URL``) for the database. The
index is keyed by the resolved commit, so re-running at the same commit with the
same settings replaces that build and a new commit gets a new one.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from platform_rag.chunking import ChunkingConfig, chunk_documents
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, Embedder, OllamaEmbedder
from platform_rag.snapshot import build_corpus
from platform_rag.store import IndexKey, chunking_label, save_index

DEFAULT_DATABASE_URL = "postgresql+asyncpg://platform:platform@localhost:5432/platform"


async def build_index(
    engine: AsyncEngine,
    repo: Path,
    rev: str,
    embedder: Embedder,
    *,
    config: ChunkingConfig | None = None,
    contextual: bool = True,
) -> tuple[IndexKey, int]:
    """Chunk and embed the corpus at ``rev`` and save it; returns the index key and chunk count."""
    chunking = config or ChunkingConfig()
    corpus = build_corpus(repo, rev=rev)
    chunks = chunk_documents(corpus.documents, chunking)
    vectors = embedder.embed_documents([c.indexed_text(contextual=contextual) for c in chunks])
    key = IndexKey(corpus.snapshot, chunking_label(chunking), embedder.name, contextual)
    await save_index(engine, key, chunks, vectors)
    return key, len(chunks)


async def _run(args: argparse.Namespace) -> IndexKey:
    embedder = CachedEmbedder(OllamaEmbedder(args.embed_model, base_url=args.ollama_url), args.cache)
    engine = create_async_engine(args.database_url)
    try:
        key, count = await build_index(engine, args.repo, args.rev, embedder)
    finally:
        await engine.dispose()
    sys.stdout.write(f"indexed {count} chunks at {key.snapshot[:12]} with {key.embedding_model}\n")
    return key


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the advisor's retrieval index in Postgres.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--rev", default="HEAD")
    parser.add_argument("--embed-model", default="bge-m3", help="chosen by the ablation (ADR-003)")
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))
    parser.add_argument(
        "--database-url",
        default=os.environ.get("PLATFORM_DATABASE_URL") or os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL,
    )
    asyncio.run(_run(parser.parse_args(argv)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
