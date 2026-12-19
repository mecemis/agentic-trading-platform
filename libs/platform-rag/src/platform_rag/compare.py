"""Compare two answer runs on the same golden questions, graded by the same judge.

Run::

    uv run rag-answer-compare     # advisor vs baseline -> evals/reports/advisor-vs-baseline.md

Each metric pairs only the questions graded in both runs, and the difference
comes with a paired bootstrap interval: a gap whose interval spans 0 is not a
difference this set can show. The per-question win and loss count says whether
a gap is many small changes or a few large ones.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal

from platform_rag.answer_run import VERDICTS, load_records, verdict_from_record
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenQuestion, load_golden
from platform_rag.judge import Verdict
from platform_rag.stats import paired_bootstrap

ADVISOR_VERDICTS = Path("evals/answers/advisor/verdicts.json")
DEFAULT_OUT = Path("evals/reports/advisor-vs-baseline.md")
RANK = {"correct": 2, "partially_correct": 1, "incorrect": 0}

Field = Literal["correctness", "faithfulness"]
Score = Callable[[Verdict], bool]

METRICS: list[tuple[str, Field, Score]] = [
    ("correct", "correctness", lambda v: v.correctness == "correct"),
    ("correct or partial", "correctness", lambda v: v.correctness in ("correct", "partially_correct")),
    ("faithful (supported)", "faithfulness", lambda v: v.faithfulness == "supported"),
]
SLICES: list[tuple[str, Callable[[GoldenQuestion], bool]]] = [
    ("all", lambda q: True),
    ("en", lambda q: q.lang == "en"),
    ("tr", lambda q: q.lang == "tr"),
    ("unanswerable", lambda q: q.kind == "unanswerable"),
]


def paired_scores(
    questions: Sequence[GoldenQuestion],
    candidate: Mapping[str, Verdict],
    baseline: Mapping[str, Verdict],
    score: Score,
    *,
    needs: Field = "correctness",
) -> tuple[list[float], list[float]]:
    graded = [
        q.id
        for q in questions
        if q.id in candidate
        and q.id in baseline
        and getattr(candidate[q.id], needs) is not None
        and getattr(baseline[q.id], needs) is not None
    ]
    return [float(score(candidate[i])) for i in graded], [float(score(baseline[i])) for i in graded]


def _row(name: str, candidate: list[float], baseline: list[float]) -> str:
    if not candidate:
        return f"| {name} | 0 | n/a | n/a | n/a |"
    gap = paired_bootstrap(candidate, baseline)
    c, b = sum(candidate) / len(candidate), sum(baseline) / len(baseline)
    return f"| {name} | {len(candidate)} | {c:.2f} | {b:.2f} | {gap.mean:+.2f} [{gap.low:+.2f}, {gap.high:+.2f}] |"


def _wins(
    questions: Sequence[GoldenQuestion], candidate: Mapping[str, Verdict], baseline: Mapping[str, Verdict], name: str
) -> str:
    better = worse = same = 0
    for q in questions:
        c, b = candidate.get(q.id), baseline.get(q.id)
        if c is None or b is None or c.correctness is None or b.correctness is None:
            continue
        diff = RANK[c.correctness] - RANK[b.correctness]
        better, worse, same = better + (diff > 0), worse + (diff < 0), same + (diff == 0)
    return f"Per question (correct > partial > incorrect): {name} better on {better}, worse on {worse}, same on {same}."


def render_comparison(
    questions: Sequence[GoldenQuestion],
    candidate: Mapping[str, Verdict],
    baseline: Mapping[str, Verdict],
    *,
    names: tuple[str, str],
) -> str:
    first, second = names
    lines = [
        f"# Answer quality: {first} vs {second}",
        "",
        "Same golden questions, same judge. Each row pairs the questions graded in both runs;",
        "the gap is "
        f"{first} minus {second} with a 95% paired bootstrap interval (it spans 0 when the set cannot tell).",
    ]
    for metric, field, score in METRICS:
        lines += ["", f"## {metric}", "", f"| slice | n | {first} | {second} | gap [95% CI] |", "|---|---|---|---|---|"]
        for name, keep in SLICES:
            group = [q for q in questions if keep(q)]
            lines.append(_row(name, *paired_scores(group, candidate, baseline, score, needs=field)))
    lines += ["", _wins(questions, candidate, baseline, first)]
    return "\n".join(lines) + "\n"


def _verdicts(path: Path) -> dict[str, Verdict]:
    _, records = load_records(path)
    return {r["question_id"]: verdict_from_record(r) for r in records}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--candidate", type=Path, default=ADVISOR_VERDICTS)
    parser.add_argument("--baseline", type=Path, default=VERDICTS)
    parser.add_argument("--names", nargs=2, default=["advisor", "baseline"])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    report = render_comparison(
        golden.questions, _verdicts(args.candidate), _verdicts(args.baseline), names=(args.names[0], args.names[1])
    )
    args.out.write_text(report, encoding="utf-8")
    sys.stdout.write(f"wrote {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
