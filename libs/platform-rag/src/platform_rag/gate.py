"""CI-tier retrieval gate: fail the build when retrieval is reliably worse than the stored baseline.

Retrieval on a pinned snapshot is deterministic, so every per-question change
is real. What is uncertain is whether it generalises beyond these questions.
A metric fails when the paired bootstrap interval of (current - baseline)
lies entirely below zero; smaller changes pass but are listed by question.

Only arms that need no model run here (GitHub Actions has no Ollama). Dense
arms belong to the local tier (``rag-ablation``).

Run::

    uv run rag-gate            # compare with evals/baselines/retrieval.json
    uv run rag-gate --record   # after a deliberate change: new golden set, re-pin, better retriever
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from platform_rag.ablation import QuestionResult, lexical_arms, run_ablation
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, load_golden
from platform_rag.snapshot import build_corpus
from platform_rag.stats import Interval, paired_bootstrap

GATE_ARMS = ("lexical+ctx",)
GATE_METRICS = ("recall@10", "mrr@10", "ndcg@10")
DEFAULT_BASELINE = Path("evals/baselines/retrieval.json")
_DECIMALS = 6

Scores = Mapping[str, Mapping[str, float]]


class BaselineMismatchError(ValueError):
    """The baseline was recorded for another snapshot or another golden set."""


@dataclass(frozen=True, slots=True)
class Baseline:
    snapshot: str
    arms: Mapping[str, Scores]


@dataclass(frozen=True, slots=True)
class Verdict:
    arm: str
    metric: str
    baseline: float
    current: float
    diff: Interval
    worse: tuple[str, ...]

    @property
    def regressed(self) -> bool:
        return self.diff.high < 0


def save_baseline(path: Path, results: Mapping[str, Sequence[QuestionResult]], *, snapshot: str) -> None:
    arms = {
        arm: {r.question_id: {m: round(r.scores[m], _DECIMALS) for m in GATE_METRICS} for r in per_question}
        for arm, per_question in sorted(results.items())
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"snapshot": snapshot, "arms": arms}, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def load_baseline(path: Path) -> Baseline:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Baseline(snapshot=str(raw["snapshot"]), arms=raw["arms"])


def compare(baseline: Baseline, results: Mapping[str, Sequence[QuestionResult]], *, snapshot: str) -> list[Verdict]:
    if baseline.snapshot != snapshot:
        raise BaselineMismatchError(
            f"baseline snapshot {baseline.snapshot[:12]} != golden snapshot {snapshot[:12]}; re-record with --record"
        )
    verdicts: list[Verdict] = []
    for arm, base in baseline.arms.items():
        current = {r.question_id: r.scores for r in results.get(arm, [])}
        if set(current) != set(base):
            raise BaselineMismatchError(f"{arm}: the golden set changed since the baseline; re-record with --record")
        ids = sorted(base)
        for metric in GATE_METRICS:
            before = [base[q][metric] for q in ids]
            after = [round(current[q][metric], _DECIMALS) for q in ids]
            worse = tuple(q for q, b, a in zip(ids, before, after, strict=True) if a < b)
            verdicts.append(Verdict(arm, metric, _mean(before), _mean(after), paired_bootstrap(after, before), worse))
    return verdicts


def render_gate(verdicts: Sequence[Verdict]) -> str:
    rows = ["| arm | metric | baseline | current | Δ [95% CI] | verdict |", "|---|---|---|---|---|---|"]
    for v in verdicts:
        status = "REGRESSED" if v.regressed else "ok"
        diff = f"{v.diff.mean:+.3f} [{v.diff.low:+.3f}, {v.diff.high:+.3f}]"
        rows.append(f"| {v.arm} | {v.metric} | {v.baseline:.3f} | {v.current:.3f} | {diff} | {status} |")
    notes = [f"- {v.arm} {v.metric} worse on: {', '.join(v.worse)}" for v in verdicts if v.worse]
    return "\n".join([*rows, *([""] + notes if notes else [])])


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--record", action="store_true", help="write the baseline instead of checking against it")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--repo", type=Path, default=Path("."))
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    arms = [arm for arm in lexical_arms() if arm.name in GATE_ARMS]
    results = run_ablation(corpus, golden, arms)
    if args.record:
        save_baseline(args.baseline, results, snapshot=golden.snapshot)
        sys.stdout.write(f"recorded {args.baseline} ({len(golden.retrievable)} questions)\n")
        return 0
    try:
        verdicts = compare(load_baseline(args.baseline), results, snapshot=golden.snapshot)
    except BaselineMismatchError as exc:
        sys.stderr.write(f"rag-gate: {exc}\n")
        return 2
    sys.stdout.write(render_gate(verdicts) + "\n")
    return 1 if any(v.regressed for v in verdicts) else 0


if __name__ == "__main__":
    raise SystemExit(main())
