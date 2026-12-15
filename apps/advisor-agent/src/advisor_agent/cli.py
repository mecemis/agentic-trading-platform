"""Ask the advisor from a terminal.

Run::

    uv run advisor ask "What happens to an intent when the kill switch is on?"
    uv run advisor ask --rev 4d9108c "Kill switch açıkken intent'e ne olur?"

The corpus is read from a git revision (``HEAD`` by default) and embedded with
``bge-m3`` through Ollama; embeddings are cached, so only changed chunks cost time.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from platform_rag.chunking import ChunkingConfig, chunk_documents
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, OllamaEmbedder
from platform_rag.llm import eval_client
from platform_rag.retrieval import DenseRetriever
from platform_rag.snapshot import build_corpus

from advisor_agent.graph import AdvisorResult, Deps, ask

DEFAULT_MODEL = "qwen2.5:14b"


def render(result: AdvisorResult) -> str:
    lines = [f"error: {result.error}"] if result.error and result.answer is None else []
    if result.answer is not None:
        lines.append(result.answer.text)
        if result.answer.citations:
            lines.append(f"\nsources: {', '.join(result.answer.citations)}")
        if result.answer.invalid_citations:
            lines.append(f"not retrieved, dropped: {', '.join(result.answer.invalid_citations)}")
    lines.append(f"\nroute: {result.route or 'none'} · {' → '.join(result.trajectory)}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The platform advisor.")
    sub = parser.add_subparsers(dest="command", required=True)
    ask_parser = sub.add_parser("ask", help="answer one question")
    ask_parser.add_argument("question")
    ask_parser.add_argument("--rev", default="HEAD")
    ask_parser.add_argument("--repo", type=Path, default=Path("."))
    ask_parser.add_argument("--backend", default="ollama")
    ask_parser.add_argument("--model", default=DEFAULT_MODEL)
    ask_parser.add_argument("--router-model", default=None, help="defaults to --model (one model stays loaded)")
    ask_parser.add_argument("--embed-model", default="bge-m3")
    ask_parser.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))
    args = parser.parse_args(argv)

    corpus = build_corpus(args.repo, rev=args.rev)
    embedder = CachedEmbedder(OllamaEmbedder(args.embed_model, base_url=DEFAULT_OLLAMA_URL), args.cache)
    retriever = DenseRetriever(chunk_documents(corpus.documents, ChunkingConfig()), embedder, contextual=True)
    deps = Deps(
        client=eval_client(args.backend),
        router_model=args.router_model or args.model,
        answer_model=args.model,
        retriever=retriever,
    )
    result = asyncio.run(ask(deps, args.question))
    sys.stdout.write(render(result) + "\n")
    return 1 if result.error else 0


if __name__ == "__main__":
    raise SystemExit(main())
