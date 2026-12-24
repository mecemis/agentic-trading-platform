"""Ask the advisor from a terminal.

Run::

    uv run advisor ask "What happens to an intent when the kill switch is on?"
    uv run advisor ask --rev 4d9108c "Kill switch açıkken intent'e ne olur?"
    uv run advisor chat                      # a conversation: follow-ups, clarifying questions
    uv run advisor serve                     # HTTP on 127.0.0.1:8021 (see advisor_agent.api)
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
from typing import Any
from uuid import uuid4

from platform_rag.chunking import ChunkingConfig, chunk_documents
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, OllamaEmbedder
from platform_rag.llm import eval_client
from platform_rag.retrieval import DenseRetriever
from platform_rag.snapshot import build_corpus
from platform_security import JWTSettings

from advisor_agent.conversation import Advisor, Conversation, SwitchingAdvisor
from advisor_agent.graph import AdvisorResult, Deps, ask
from advisor_agent.live import Services
from advisor_agent.model_choice import ResearchModelChoice
from advisor_agent.tools import ReadOnlyServices, ServiceURLs, mint_viewer_token

DEFAULT_MODEL = "qwen2.5:14b"
DEFAULT_PORT = 8021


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


def add_model_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--rev", default="HEAD", help="git revision the corpus is read from")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--backend", default="ollama")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--router-model", default=None, help="defaults to --model (one model stays loaded)")
    parser.add_argument("--embed-model", default="bge-m3")
    parser.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))


def build_deps(args: argparse.Namespace, *, services: Services | None) -> tuple[Deps, str]:
    """The advisor's dependencies from parsed arguments, and the corpus commit they read."""
    corpus = build_corpus(args.repo, rev=args.rev)
    embedder = CachedEmbedder(OllamaEmbedder(args.embed_model, base_url=DEFAULT_OLLAMA_URL), args.cache)
    retriever = DenseRetriever(chunk_documents(corpus.documents, ChunkingConfig()), embedder, contextual=True)
    deps = Deps(
        client=eval_client(args.backend),
        router_model=args.router_model or args.model,
        answer_model=args.model,
        retriever=retriever,
        services=services,
    )
    return deps, corpus.snapshot


def build_app_from_env() -> Any:
    """The HTTP app for ``scripts/run_services.sh`` (``uvicorn --factory``).

    The runner passes no arguments, so the model settings come from the
    environment: ``ADVISOR_MODEL``, ``ADVISOR_ROUTER_MODEL``, ``ADVISOR_EMBED_MODEL``,
    ``ADVISOR_BACKEND`` and ``ADVISOR_TRACING=1``. These are the fallback: a
    source and model picked for the advisor in Settings win from the next question. Live-status tools need
    ``ADVISOR_SERVICE_TOKEN``; the runner exports the ``SERVICE_URL_*`` they call.
    """
    from advisor_agent.api import build_app

    parser = argparse.ArgumentParser()
    add_model_arguments(parser)
    args = parser.parse_args([])
    args.model = os.environ.get("ADVISOR_MODEL", args.model)
    args.router_model = os.environ.get("ADVISOR_ROUTER_MODEL") or args.router_model
    args.embed_model = os.environ.get("ADVISOR_EMBED_MODEL", args.embed_model)
    args.backend = os.environ.get("ADVISOR_BACKEND", args.backend)
    deps, _ = build_deps(args, services=services_from_env())
    tracing = os.environ.get("ADVISOR_TRACING", "") == "1"
    return build_app(_conversation(deps), jwt_settings=JWTSettings(), tracing=tracing)


def _conversation(deps: Deps) -> Conversation:
    """Follow the source and model Settings picks for the advisor, when the research service is known.

    The runner exports ``SERVICE_URL_LLM_RESEARCH``; without it (a bare
    ``serve``) the advisor runs on the models it was started with.
    """
    research = os.environ.get("SERVICE_URL_LLM_RESEARCH")
    if not research:
        return Advisor(deps)
    return SwitchingAdvisor(deps, ResearchModelChoice(research))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The platform advisor.")
    sub = parser.add_subparsers(dest="command", required=True)
    ask_parser = sub.add_parser("ask", help="answer one question")
    ask_parser.add_argument("question")
    chat_parser = sub.add_parser("chat", help="a conversation; an empty line ends it")
    serve_parser = sub.add_parser("serve", help="the HTTP endpoint (needs SECURITY_JWT_* to verify callers)")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=int(os.environ.get("ADVISOR_PORT", DEFAULT_PORT)))
    serve_parser.add_argument("--tracing", action="store_true", help="export OpenTelemetry spans over OTLP")
    for command in (ask_parser, chat_parser, serve_parser):
        add_model_arguments(command)
    mint = sub.add_parser("mint-token", help="print a viewer token for ADVISOR_SERVICE_TOKEN (needs SECURITY_JWT_*)")
    mint.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)

    if args.command == "mint-token":
        sys.stdout.write(mint_viewer_token(JWTSettings(), ttl=timedelta(days=args.days)) + "\n")
        return 0

    deps, _ = build_deps(args, services=services_from_env())
    if args.command == "serve":
        import uvicorn  # only the server needs it

        from advisor_agent.api import build_app

        app = build_app(Advisor(deps), jwt_settings=JWTSettings(), tracing=args.tracing)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0
    if args.command == "chat":
        asyncio.run(chat(Advisor(deps), read=_read_line, write=sys.stdout.write))
        return 0
    result = asyncio.run(ask(deps, args.question))
    sys.stdout.write(render(result) + "\n")
    return 1 if result.error else 0


if __name__ == "__main__":
    raise SystemExit(main())
