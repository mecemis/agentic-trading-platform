"""Check the golden set against its pinned snapshot and show progress to the targets.

Run::

    uv run rag-golden-check            # every evals/retrieval/golden-*.json

Exits non-zero when a label names a document that is not in the snapshot or a
cross-lingual pair is broken.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence, Set
from pathlib import Path

from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenSet, load_golden
from platform_rag.snapshot import build_corpus

TARGET_QUESTIONS = 300
TARGET_HUMAN = TARGET_QUESTIONS // 3
KIND_ORDER = ("answerable", "multi-hop", "unanswerable")


def find_problems(golden: GoldenSet, doc_ids: Set[str]) -> list[str]:
    by_id = {q.id: q for q in golden.questions}
    problems: list[str] = []
    for q in golden.questions:
        missing = sorted(q.gold - doc_ids)
        if missing:
            problems.append(f"{q.id}: gold not in snapshot {golden.snapshot[:12]}: {', '.join(missing)}")
        if q.pair is None:
            continue
        twin = by_id.get(q.pair)
        if twin is None:
            problems.append(f"{q.id}: pair {q.pair} does not exist")
        elif twin.lang == q.lang:
            problems.append(f"{q.id}: pair {q.pair} has the same language ({q.lang})")
    return problems


def summarize(golden: GoldenSet) -> str:
    questions = golden.questions
    origins = Counter(q.origin for q in questions)
    kinds = Counter((q.origin, q.kind) for q in questions)
    rows = [
        f"| {origin} | " + " | ".join(str(kinds[origin, kind]) for kind in KIND_ORDER) + " |"
        for origin in sorted(origins)
    ]
    lines = [
        f"snapshot {golden.snapshot[:12]}: {len(questions)} / {TARGET_QUESTIONS} questions, "
        f"human {origins['human']} / {TARGET_HUMAN}",
        "",
        "| origin | " + " | ".join(KIND_ORDER) + " |",
        "|---|" + "---|" * len(KIND_ORDER),
        *rows,
        "",
        "lang: " + _counts(Counter(q.lang for q in questions)),
        "slice: " + _counts(Counter(q.slice for q in questions)),
        f"unreviewed: {sum(not q.reviewed for q in questions)}",
        f"without a reference answer: {sum(q.reference is None for q in questions)}",
    ]
    return "\n".join(lines)


def _counts(counter: Counter[str]) -> str:
    return ", ".join(f"{key} {value}" for key, value in sorted(counter.items()))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("golden", nargs="*", type=Path, help=f"golden files; default {DEFAULT_GOLDEN_GLOB}")
    parser.add_argument("--repo", type=Path, default=Path("."))
    args = parser.parse_args(argv)

    paths = args.golden or sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB))
    golden = load_golden(*paths)
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    problems = find_problems(golden, {d.doc_id for d in corpus.documents})
    sys.stdout.write(summarize(golden) + "\n")
    for problem in problems:
        sys.stdout.write(f"PROBLEM {problem}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
