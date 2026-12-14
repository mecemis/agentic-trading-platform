"""Draft golden questions with an LLM into a review file; a person decides what enters the set.

Run::

    uv run rag-golden-draft                                  # qwen2.5:14b on Ollama
    uv run rag-golden-draft --backend cli --model sonnet     # Claude Code login

Documents already labelled in the golden set are skipped so drafts widen
coverage. Output: ``.cache/rag/drafts.json`` with the accepted drafts in golden
format, the rejected ones with their reasons, and the drafter's model and
prompt hash.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from platform_llm.base import LLMClient

from platform_rag.documents import Document, SourceKind
from platform_rag.drafting import (
    Candidate,
    draft_multi_hop,
    draft_question,
    draft_unanswerable,
    multi_hop_pairs,
    prompt_hash,
    reject_reason,
    sample_documents,
    to_golden_entries,
)
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, load_golden
from platform_rag.llm import eval_client
from platform_rag.snapshot import build_corpus

DEFAULT_QUOTAS = {SourceKind.DOCSTRING: 80, SourceKind.MARKDOWN: 60, SourceKind.COMMIT: 25}


@dataclass(frozen=True)
class DraftPlan:
    quotas: dict[SourceKind, int] = field(default_factory=lambda: dict(DEFAULT_QUOTAS))
    multi_hop: int = 35
    unanswerable: int = 30
    tr_share: float = 0.3
    seed: int = 0


async def run_drafts(
    client: LLMClient,
    model: str,
    docs: Sequence[Document],
    plan: DraftPlan,
    *,
    components: Sequence[str],
    existing: Sequence[str],
    exclude: frozenset[str] = frozenset(),
) -> tuple[list[Candidate], list[dict[str, object]]]:
    rng = random.Random(plan.seed)
    seen = list(existing)
    accepted: list[Candidate] = []
    rejected: list[dict[str, object]] = []

    def lang() -> str:
        return "tr" if rng.random() < plan.tr_share else "en"

    def keep(candidate: Candidate, passage: str) -> None:
        reason = reject_reason(candidate, passage, seen)
        if reason is None:
            accepted.append(candidate)
            seen.append(candidate.question)
        else:
            rejected.append({"question": candidate.question, "gold": list(candidate.gold), "reason": reason})

    for doc in sample_documents(docs, plan.quotas, seed=plan.seed, exclude=exclude):
        keep(await draft_question(client, model, doc, lang=lang()), doc.text)
    for first, second in multi_hop_pairs(docs, n=plan.multi_hop, seed=plan.seed, exclude=exclude):
        keep(await draft_multi_hop(client, model, first, second, lang=lang()), f"{first.text}\n{second.text}")
    for _ in range(plan.unanswerable):
        keep(await draft_unanswerable(client, model, components, lang=lang()), "")
    return accepted, rejected


def refilter(
    entries: Sequence[dict[str, Any]], *, existing: Sequence[str]
) -> tuple[list[dict[str, Any]], list[dict[str, object]]]:
    """Re-check an earlier run's accepted drafts with today's filters (echo was checked when drafted)."""
    seen = list(existing)
    kept: list[dict[str, Any]] = []
    rejected: list[dict[str, object]] = []
    for entry in entries:
        candidate = Candidate(str(entry["question"]), None, "", "", "", tuple(entry["gold"]), "", usable=True)
        reason = reject_reason(candidate, "", seen)
        if reason is None:
            kept.append(entry)
            seen.append(candidate.question)
        else:
            rejected.append({"question": candidate.question, "gold": list(candidate.gold), "reason": reason})
    return kept, rejected


def _next_number(entries: Sequence[dict[str, Any]]) -> int:
    return max((int(str(e["id"]).lstrip("d")) for e in entries), default=0) + 1


def _components(repo: Path) -> list[str]:
    return sorted(p.name for parent in ("apps", "libs") for p in (repo / parent).iterdir() if p.is_dir())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--backend", default="ollama")
    parser.add_argument("--model", default="qwen2.5:14b")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--tr-share", type=float, default=0.3)
    parser.add_argument("--docstrings", type=int, default=DEFAULT_QUOTAS[SourceKind.DOCSTRING])
    parser.add_argument("--markdown", type=int, default=DEFAULT_QUOTAS[SourceKind.MARKDOWN])
    parser.add_argument("--commits", type=int, default=DEFAULT_QUOTAS[SourceKind.COMMIT])
    parser.add_argument("--multi-hop", type=int, default=DraftPlan().multi_hop)
    parser.add_argument("--unanswerable", type=int, default=DraftPlan().unanswerable)
    parser.add_argument("--append", action="store_true", help="re-filter the existing --out file and add to it")
    parser.add_argument("--out", type=Path, default=Path(".cache/rag/drafts.json"))
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    prior: dict[str, Any] = (
        json.loads(args.out.read_text(encoding="utf-8"))
        if args.append
        else {"questions": [], "rejected": [], "runs": []}
    )
    kept, dropped = refilter(prior["questions"], existing=[q.question for q in golden.questions])
    quotas = {
        SourceKind.DOCSTRING: args.docstrings,
        SourceKind.MARKDOWN: args.markdown,
        SourceKind.COMMIT: args.commits,
    }
    plan = DraftPlan(quotas, args.multi_hop, args.unanswerable, args.tr_share, args.seed)
    labelled = {doc_id for q in golden.questions for doc_id in q.gold} | {g for e in kept for g in e["gold"]}
    accepted, rejected = asyncio.run(
        run_drafts(
            eval_client(args.backend),
            args.model,
            corpus.documents,
            plan,
            components=_components(args.repo),
            existing=[q.question for q in golden.questions] + [str(e["question"]) for e in kept],
            exclude=frozenset(labelled),
        )
    )
    run = {"backend": args.backend, "model": args.model, "prompt_sha": prompt_hash(), "seed": args.seed}
    report = {
        "snapshot": golden.snapshot,
        "runs": [*prior.get("runs", [prior["drafter"]] if "drafter" in prior else []), run],
        "questions": kept + to_golden_entries(accepted, start=_next_number(kept)),
        "rejected": [*prior["rejected"], *dropped, *rejected],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.stdout.write(
        f"wrote {args.out}: kept {len(kept)} earlier drafts (dropped {len(dropped)}), "
        f"{len(accepted)} new accepted, {len(rejected)} new rejected\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
