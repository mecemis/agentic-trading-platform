"""The advisor over the golden set, in the baseline's record format.

Run::

    uv run advisor-golden                                   # qwen2.5:14b, corpus at the golden snapshot
    uv run rag-judge --answers evals/answers/advisor/answers.json --out evals/answers/advisor/verdicts.json

Each question is asked once, as a fresh conversation, with no live services:
the golden set asks about the platform's code and docs. The corpus is read at
the golden set's snapshot with the baseline's retriever, k and source budget,
so the comparison isolates the graph (routing, declining, asking back).

What the graph adds is graded, not excused. Asking back on a standalone
question is recorded as a failure, and a question sent to the live path or out
of scope comes back as a refusal, which the judge's rule marks wrong unless the
question is unanswerable.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path

from platform_rag.answer import MAX_SOURCE_CHARS, Answer
from platform_rag.answer_run import answer_from_record, resume_records, save_records
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenQuestion, load_golden

from advisor_agent.cli import add_model_arguments, build_deps
from advisor_agent.graph import AdvisorResult, ask
from advisor_agent.trajectory import prompts_hash

ANSWERS = Path("evals/answers/advisor/answers.json")


def answer_record(question_id: str, result: AdvisorResult, *, model: str) -> Answer:
    if result.clarification is not None:
        return Answer(question_id, "", (), (), False, (), (), model, error=f"asked back: {result.clarification}")
    if result.answer is None:
        return Answer(question_id, "", (), (), False, (), (), model, error=result.error or "no answer")
    return replace(result.answer, question_id=question_id)


async def run_golden(
    questions: Sequence[GoldenQuestion],
    ask_one: Callable[[str], Awaitable[AdvisorResult]],
    *,
    model: str,
    done: set[str],
    on_result: Callable[[Answer], None] | None = None,
) -> list[Answer]:
    answers: list[Answer] = []
    for question in questions:
        if question.id in done:
            continue
        answer = answer_record(question.id, await ask_one(question.question), model=model)
        answers.append(answer)
        if on_result:
            on_result(answer)
    return answers


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Answer every golden question with the advisor graph.")
    add_model_arguments(parser)
    parser.add_argument("--out", type=Path, default=ANSWERS)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    args.rev = golden.snapshot
    deps, snapshot = build_deps(args, services=None)
    meta = {
        "snapshot": snapshot,
        "generator": f"advisor:{args.backend}:{args.model}",
        "prompt_sha": prompts_hash(),
        "retriever": f"{args.embed_model}:dense+ctx",
        "k": deps.k,
        "max_source_chars": MAX_SOURCE_CHARS,
    }
    records = [answer_from_record(r) for r in resume_records(args.out, meta, args.fresh)]

    def keep(answer: Answer) -> None:
        records.append(answer)
        save_records(args.out, meta, records)
        sys.stdout.write(f"{len(records)}/{len(golden.questions)} {answer.question_id}\n")
        sys.stdout.flush()

    asyncio.run(
        run_golden(
            golden.questions,
            lambda text: ask(deps, text),
            model=args.model,
            done={r.question_id for r in records},
            on_result=keep,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
