"""Find the document ids that answer a question, for writing golden-set labels.

Write the question first, then search: searching first tempts you to echo the
corpus wording, which flatters retrieval. Copy the ids that answer it into
``gold``.

Run::

    uv run rag-search "what happens to an intent when the kill switch is on"
    uv run rag-search --lexical "OutboxDispatcher"        # no Ollama needed
    uv run rag-search --doc apps/risk-engine-svc/src       # list ids under a path
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from platform_rag.chunking import ChunkingConfig, chunk_documents
from platform_rag.documents import Document
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, OllamaEmbedder
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, load_golden
from platform_rag.retrieval import DenseRetriever, LexicalRetriever, Retriever
from platform_rag.snapshot import build_corpus

SNIPPET_CHARS = 120
CHUNK_DEPTH_PER_DOC = 5


@dataclass(frozen=True, slots=True)
class FoundDocument:
    rank: int
    doc_id: str
    score: float
    snippet: str


def find_documents(retriever: Retriever, query: str, *, k: int) -> list[FoundDocument]:
    """The top ``k`` documents, each at the rank of its best chunk."""
    found: dict[str, FoundDocument] = {}
    for rank, hit in enumerate(retriever.search(query, k * CHUNK_DEPTH_PER_DOC), start=1):
        for doc_id in hit.chunk.doc_ids:
            if doc_id not in found and len(found) < k:
                found[doc_id] = FoundDocument(rank, doc_id, hit.score, _snippet(hit.chunk.text))
    return list(found.values())


def list_documents(documents: Sequence[Document], prefix: str) -> list[Document]:
    return sorted((d for d in documents if d.doc_id.startswith(prefix)), key=lambda d: d.doc_id)


def render_hits(found: Sequence[FoundDocument]) -> str:
    lines = [f"{f.rank:>3}  {f.score:.3f}  {f.doc_id}\n           {f.snippet}" for f in found]
    return "\n".join(lines)


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= SNIPPET_CHARS else flat[: SNIPPET_CHARS - 1] + "…"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("query", nargs="?", help="the question, as you would ask it")
    parser.add_argument("--doc", help="list the document ids that start with this path instead of searching")
    parser.add_argument("-k", type=int, default=10)
    parser.add_argument("--lexical", action="store_true", help="BM25 only, no embedding model needed")
    parser.add_argument("--rev", help="corpus revision; defaults to the golden set's snapshot")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--embed-model", default="bge-m3")
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))
    args = parser.parse_args(argv)
    if not args.query and not args.doc:
        parser.error("give a query or --doc PREFIX")

    rev = args.rev or load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB))).snapshot
    corpus = build_corpus(args.repo, rev=rev)
    sys.stdout.write(f"snapshot {corpus.snapshot[:12]}\n")
    if args.doc:
        for doc in list_documents(corpus.documents, args.doc):
            sys.stdout.write(f"{doc.doc_id}\n")
        return 0

    chunks = chunk_documents(corpus.documents, ChunkingConfig())
    retriever: Retriever
    if args.lexical:
        retriever = LexicalRetriever(chunks, contextual=True)
    else:
        embedder = CachedEmbedder(OllamaEmbedder(args.embed_model, base_url=args.ollama_url), args.cache)
        retriever = DenseRetriever(chunks, embedder, contextual=True)
    sys.stdout.write(render_hits(find_documents(retriever, args.query, k=args.k)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
