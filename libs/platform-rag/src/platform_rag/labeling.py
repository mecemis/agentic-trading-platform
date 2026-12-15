"""Label answers by hand, to measure how far the judge can be trusted.

The rater sees the question, the reference, the sources and the answer, never
the judge's verdict. The sample is fixed by its seed, so a second pass a week
later rates the same answers and measures the rater's own consistency, which
is the ceiling the judge is held to.

Run in a terminal (it asks one key per answer and saves after each)::

    uv run rag-label                           # 50 answers into evals/answers/labels-owner.json
    uv run rag-label --out evals/answers/labels-owner-2.json   # the re-label a week later
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from platform_rag.answer import Answer, sources_block
from platform_rag.answer_run import ANSWERS, VERDICTS, answer_from_record, load_records, verdict_from_record
from platform_rag.chunking import Chunk, ChunkingConfig, chunk_documents
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenQuestion, load_golden
from platform_rag.judge import UNANSWERABLE_REFERENCE, Verdict
from platform_rag.retrieval import Hit
from platform_rag.snapshot import build_corpus

CORRECTNESS_KEYS = {"c": "correct", "p": "partially_correct", "i": "incorrect"}
FAITHFULNESS_KEYS = {"s": "supported", "p": "partially_supported", "u": "unsupported"}
DEFAULT_SAMPLE = 50
SOURCE_CHARS = 700


@dataclass(frozen=True, slots=True)
class Label:
    question_id: str
    correctness: str | None
    faithfulness: str


def calibration_sample(
    questions: Sequence[GoldenQuestion], verdicts: Mapping[str, Verdict], *, n: int, seed: int
) -> list[GoldenQuestion]:
    """Answers the judge model graded (rule verdicts need no calibration); every human question is kept."""
    judged = [q for q in questions if q.id in verdicts and verdicts[q.id].judge != "rule"]
    humans = [q for q in judged if q.origin == "human"]
    others = [q for q in judged if q.origin != "human"]
    rng = random.Random(seed)
    picked = humans + rng.sample(others, max(0, min(n - len(humans), len(others))))
    rng.shuffle(picked)
    return picked


def ask_label(question: GoldenQuestion, answer: Answer, *, sources: str, ask: Callable[[str], str]) -> Label:
    reference = UNANSWERABLE_REFERENCE if question.kind == "unanswerable" else question.reference
    screen = "\n".join(
        [
            "=" * 80,
            sources,
            "-" * 80,
            f"QUESTION   {question.question}",
            f"REFERENCE  {reference or '(none)'}",
            f"ANSWER     {answer.text}",
            "-" * 80,
        ]
    )
    correctness = None
    if reference:
        correctness = _choose(f"{screen}\ncorrectness? [c]orrect [p]artial [i]ncorrect > ", CORRECTNESS_KEYS, ask)
        screen = ""
    faithfulness = _choose(
        f"{screen}\nfaithful to the sources? [s]upported [p]artial [u]nsupported > ", FAITHFULNESS_KEYS, ask
    )
    return Label(question.id, correctness, faithfulness)


def _choose(prompt: str, keys: Mapping[str, str], ask: Callable[[str], str]) -> str:
    reply = ask(prompt).strip().lower()
    while reply not in keys:
        reply = ask(f"one of {'/'.join(keys)} > ").strip().lower()
    return keys[reply]


def _short_sources(answer: Answer, chunks: Mapping[str, Chunk]) -> str:
    hits = [Hit(replace(chunks[c], text=chunks[c].text[:SOURCE_CHARS]), 0.0) for c in answer.chunk_ids if c in chunks]
    return sources_block(hits)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--rater", default="owner")
    parser.add_argument("-n", type=int, default=DEFAULT_SAMPLE)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, default=Path("evals/answers/labels-owner.json"))
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    answers = {r["question_id"]: answer_from_record(r) for r in load_records(ANSWERS)[1]}
    verdicts = {r["question_id"]: verdict_from_record(r) for r in load_records(VERDICTS)[1]}
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    chunks = {c.chunk_id: c for c in chunk_documents(corpus.documents, ChunkingConfig())}
    sample = calibration_sample(golden.questions, verdicts, n=args.n, seed=args.seed)
    meta = {"rater": args.rater, "seed": args.seed, "n": len(sample)}
    labels: list[dict[str, object]] = (
        json.loads(args.out.read_text(encoding="utf-8"))["records"] if args.out.exists() else []
    )
    done = {str(label["question_id"]) for label in labels}
    for number, question in enumerate(sample, start=1):
        if question.id in done:
            continue
        sys.stdout.write(f"\n[{number}/{len(sample)}] {question.id}\n")
        label = ask_label(
            question, answers[question.id], sources=_short_sources(answers[question.id], chunks), ask=input
        )
        labels.append(asdict(label))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"meta": meta, "records": labels}, indent=1) + "\n", encoding="utf-8")
    sys.stdout.write(f"done: {len(labels)} labels in {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
