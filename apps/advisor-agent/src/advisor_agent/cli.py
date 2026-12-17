"""Ask the advisor from a terminal.

Run::

    uv run advisor ask "What happens to an intent when the kill switch is on?"
    uv run advisor ask --rev 4d9108c "Kill switch açıkken intent'e ne olur?"
    uv run advisor chat                      # a conversation: follow-ups, clarifying questions
    uv run advisor mint-token --days 30      # operator, once, in a shell with SECURITY_JWT_SECRET

The corpus is read from a git revision (``HEAD`` by default) and embedded with
``bge-m3`` through Ollama; embeddings are cached, so only changed chunks cost time.
Live-status questions need ``ADVISOR_SERVICE_TOKEN`` (a viewer token from
``mint-token``) and the services at ``SERVICE_URL_*``; without a token they are
declined with the reason.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from platform_rag.chunking import ChunkingConfig, chunk_documents
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, OllamaEmbedder
from platform_rag.llm import eval_client
from platform_rag.retrieval import DenseRetriever
from platform_rag.snapshot import build_corpus
from platform_security import JWTSettings

from advisor_agent.conversation import Advisor
from advisor_agent.graph import AdvisorResult, Deps, ask
from advisor_agent.tools import ReadOnlyServices, ServiceURLs, mint_viewer_token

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


class Conversation(Protocol):
    async def ask(self, thread_id: str, question: str) -> AdvisorResult: ...
    async def reply(self, thread_id: str, text: str) -> AdvisorResult: ...


async def chat(advisor: Conversation, *, read: Callable[[str], str | None], write: Callable[[str], object]) -> None:
    """One conversation until an empty line or end of input; a pending clarification takes the next line."""
    thread = uuid4().hex
    pending = False
    while (line := read("? " if pending else "> ")) is not None and line.strip():
        result = await (advisor.reply(thread, line) if pending else advisor.ask(thread, line))
        pending = result.clarification is not None
        write(f"{result.clarification}\n" if pending else f"{render(result)}\n\n")


def _read_line(prompt: str) -> str | None:
    try:
        return input(prompt)
    except EOFError:
        return None


def services_from_env() -> ReadOnlyServices | None:
    token = os.environ.get("ADVISOR_SERVICE_TOKEN")
    return ReadOnlyServices(ServiceURLs(), token=token) if token else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The platform advisor.")
    sub = parser.add_subparsers(dest="command", required=True)
    ask_parser = sub.add_parser("ask", help="answer one question")
    ask_parser.add_argument("question")
    chat_parser = sub.add_parser("chat", help="a conversation; an empty line ends it")
    for command in (ask_parser, chat_parser):
        command.add_argument("--rev", default="HEAD")
        command.add_argument("--repo", type=Path, default=Path("."))
        command.add_argument("--backend", default="ollama")
        command.add_argument("--model", default=DEFAULT_MODEL)
        command.add_argument("--router-model", default=None, help="defaults to --model (one model stays loaded)")
        command.add_argument("--embed-model", default="bge-m3")
        command.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))
    mint = sub.add_parser("mint-token", help="print a viewer token for ADVISOR_SERVICE_TOKEN (needs SECURITY_JWT_*)")
    mint.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)

    if args.command == "mint-token":
        sys.stdout.write(mint_viewer_token(JWTSettings(), ttl=timedelta(days=args.days)) + "\n")
        return 0

    corpus = build_corpus(args.repo, rev=args.rev)
    embedder = CachedEmbedder(OllamaEmbedder(args.embed_model, base_url=DEFAULT_OLLAMA_URL), args.cache)
    retriever = DenseRetriever(chunk_documents(corpus.documents, ChunkingConfig()), embedder, contextual=True)
    deps = Deps(
        client=eval_client(args.backend),
        router_model=args.router_model or args.model,
        answer_model=args.model,
        retriever=retriever,
        services=services_from_env(),
    )
    if args.command == "chat":
        asyncio.run(chat(Advisor(deps), read=_read_line, write=sys.stdout.write))
        return 0
    result = asyncio.run(ask(deps, args.question))
    sys.stdout.write(render(result) + "\n")
    return 1 if result.error else 0


if __name__ == "__main__":
    raise SystemExit(main())
