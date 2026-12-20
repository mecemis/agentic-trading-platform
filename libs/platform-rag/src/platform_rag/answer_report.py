"""Report on the baseline answers: quality with intervals, refusals, citations, verbosity, judge agreement.

Run::

    uv run rag-answer-report          # evals/answers/*.json -> evals/reports/answers.md
    uv run rag-answer-report --answers evals/answers/advisor/answers.json \
        --verdicts evals/answers/advisor/verdicts.json --title advisor --out evals/reports/advisor-answers.md
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from platform_rag.agreement import cohen_kappa, confusion, kappa_interval
from platform_rag.answer import Answer
from platform_rag.answer_run import ANSWERS, VERDICTS, answer_from_record, load_records, verdict_from_record
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenQuestion, load_golden
from platform_rag.judge import CORRECTNESS, FAITHFULNESS, Verdict
from platform_rag.labeling import Label
from platform_rag.stats import bootstrap_mean

DEFAULT_LABELS = Path("evals/answers/labels-owner.json")
DEFAULT_OUT = Path("evals/reports/answers.md")


def render_answer_report(
    questions: Sequence[GoldenQuestion],
    answers: Mapping[str, Answer],
    verdicts: Mapping[str, Verdict],
    meta: Mapping[str, Mapping[str, Any]],
    *,
    labels: Sequence[Label],
    title: str = "baseline RAG",
    rater: str = "human",
    human_rater: bool = True,
) -> str:
    rated = [q for q in questions if q.id in answers and q.id in verdicts]
    sections = [
        _header(rated, meta, title),
        _quality(rated, verdicts),
        _refusals_and_citations(rated, answers, verdicts),
        _lengths(rated, answers, verdicts),
        _agreement(labels, verdicts, rater=rater, human_rater=human_rater),
    ]
    return "\n\n".join(sections) + "\n"


def _header(rated: Sequence[GoldenQuestion], meta: Mapping[str, Mapping[str, Any]], title: str) -> str:
    answers, judged = meta["answers"], meta["verdicts"]
    return "\n".join(
        [
            f"# Answer quality: {title}",
            "",
            f"- Generator: `{answers['generator']}`, prompt `{answers['prompt_sha']}`"
            + (f", retriever `{answers['retriever']}` k={answers['k']}" if "retriever" in answers else ""),
            f"- Judge: `{judged['judge']}`, rubric `{judged['judge_sha']}`. Refusals are graded by rule, not by the judge.",
            f"- Questions: {len(rated)}. Correctness needs a reference answer (or an unanswerable question); "
            "faithfulness is judged on every answer that is not a refusal.",
            "- Intervals: 95% percentile bootstrap over questions.",
        ]
    )


def _rate(values: Sequence[bool]) -> str:
    if not values:
        return "n/a"
    interval = bootstrap_mean([float(v) for v in values])
    return f"{interval.mean:.2f} [{interval.low:.2f}, {interval.high:.2f}] (n={len(values)})"


def _quality(rated: Sequence[GoldenQuestion], verdicts: Mapping[str, Verdict]) -> str:
    def rates(group: Sequence[GoldenQuestion]) -> list[str]:
        correctness = [verdicts[q.id].correctness for q in group if verdicts[q.id].correctness]
        faithful = [verdicts[q.id].faithfulness for q in group if verdicts[q.id].faithfulness]
        return [
            _rate([c == "correct" for c in correctness]),
            _rate([c in ("correct", "partially_correct") for c in correctness]),
            _rate([f == "supported" for f in faithful]),
        ]

    groups: list[tuple[str, Callable[[GoldenQuestion], bool]]] = [
        ("all", lambda q: True),
        ("human", lambda q: q.origin == "human"),
        ("llm", lambda q: q.origin == "llm"),
        ("en", lambda q: q.lang == "en"),
        ("tr", lambda q: q.lang == "tr"),
        ("unanswerable", lambda q: q.kind == "unanswerable"),
    ]
    rows = [
        "## Quality",
        "",
        "| slice | correct | correct or partial | faithful (supported) |",
        "|---|---|---|---|",
    ]
    for name, keep in groups:
        rows.append(f"| {name} | {' | '.join(rates([q for q in rated if keep(q)]))} |")
    return "\n".join(rows)


def _refusals_and_citations(
    rated: Sequence[GoldenQuestion], answers: Mapping[str, Answer], verdicts: Mapping[str, Verdict]
) -> str:
    answerable = [q for q in rated if q.kind != "unanswerable"]
    unanswerable = [q for q in rated if q.kind == "unanswerable"]
    spoken = [q for q in rated if not answers[q.id].refused and answers[q.id].error is None]
    spoken_answerable = [q for q in spoken if q.kind != "unanswerable"]

    def ratio(hits: int, total: int) -> str:
        return f"{hits}/{total}"

    rows = [
        "## Refusals and citations",
        "",
        "A system that refuses everything is safe and useless, so both refusal rates are shown together.",
        "",
        "| check | count |",
        "|---|---|",
        f"| generation failures | {ratio(sum(answers[q.id].error is not None for q in rated), len(rated))} |",
        f"| false refusal rate (answerable refused) | {ratio(sum(answers[q.id].refused for q in answerable), len(answerable))} |",
        "| unanswerable handled (refused or said so) | "
        f"{ratio(sum(verdicts[q.id].correctness == 'correct' for q in unanswerable), len(unanswerable))} |",
        "| answers citing an id that was not retrieved | "
        f"{ratio(sum(bool(answers[q.id].invalid_citations) for q in spoken), len(spoken))} |",
        "| answerable answers citing a gold document | "
        f"{ratio(sum(bool(set(answers[q.id].citations) & q.gold) for q in spoken_answerable), len(spoken_answerable))} |",
    ]
    return "\n".join(rows)


def _lengths(rated: Sequence[GoldenQuestion], answers: Mapping[str, Answer], verdicts: Mapping[str, Verdict]) -> str:
    rows = [
        "## Answer length by correctness",
        "",
        "If the judge favoured long answers, length would climb with the verdict.",
        "",
        "| verdict | n | mean characters |",
        "|---|---|---|",
    ]
    for verdict in CORRECTNESS:
        lengths = [len(answers[q.id].text) for q in rated if verdicts[q.id].correctness == verdict]
        mean = f"{sum(lengths) / len(lengths):,.0f}" if lengths else "n/a"
        rows.append(f"| {verdict} | {len(lengths)} | {mean} |")
    return "\n".join(rows)


def _agreement(
    labels: Sequence[Label], verdicts: Mapping[str, Verdict], *, rater: str = "human", human_rater: bool = True
) -> str:
    name = "human" if human_rater and rater == "human" else rater
    heading = f"## Judge vs {name}" if human_rater else f"## Judge vs {name} (a model, not a human)"
    rows = [heading, ""]
    if not labels:
        return "\n".join([*rows, "No human labels yet: the judge is not calibrated yet. Run `uv run rag-label`."])
    if not human_rater:
        rows += [
            f"The labels come from {name}, a model, so this is agreement between two models: it catches",
            "gross judge errors but is not a calibration against human judgement.",
            "",
        ]
    for field, classes in (("correctness", CORRECTNESS), ("faithfulness", FAITHFULNESS)):
        pairs = [
            (getattr(label, field), getattr(verdicts[label.question_id], field), label.question_id)
            for label in labels
            if label.question_id in verdicts and getattr(label, field) and getattr(verdicts[label.question_id], field)
        ]
        human = [h for h, _, _ in pairs]
        judge = [j for _, j, _ in pairs]
        agree = sum(h == j for h, j, _ in pairs)
        kappa = cohen_kappa(human, judge)
        interval = kappa_interval(human, judge)
        kappa_text = (
            "undefined"
            if kappa is None or interval is None
            else (f"{interval.mean:.2f} [{interval.low:.2f}, {interval.high:.2f}]")
        )
        rows += [f"{field}: n={len(pairs)}, raw agreement {agree}/{len(pairs)}, Cohen's kappa {kappa_text}", ""]
        table = confusion(human, judge)
        rows += [f"| {name} \\ judge | {' | '.join(classes)} |", f"|---|{'---|' * len(classes)}"]
        rows += [f"| {h} | {' | '.join(str(table.get((h, j), 0)) for j in classes)} |" for h in classes]
        rows += [""] + [f"- {qid}: {name} {h}, judge {j}" for h, j, qid in pairs if h != j] + [""]
    return "\n".join(rows).rstrip()


def _labels(path: Path) -> tuple[list[Label], str, bool]:
    """The labels, the rater's name and whether the rater is a person (``meta.human``, default true)."""
    if not path.exists():
        return [], "human", True
    data = json.loads(path.read_text(encoding="utf-8"))
    meta = data.get("meta", {})
    labels = [Label(str(r["question_id"]), r["correctness"], str(r["faithfulness"])) for r in data["records"]]
    human = bool(meta.get("human", True))
    return labels, str(meta.get("rater", "human")) if not human else "human", human


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--answers", type=Path, default=ANSWERS)
    parser.add_argument("--verdicts", type=Path, default=VERDICTS)
    parser.add_argument("--title", default="baseline RAG")
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    answer_meta, answer_records = load_records(args.answers)
    verdict_meta, verdict_records = load_records(args.verdicts)
    labels, rater, human = _labels(args.labels)
    report = render_answer_report(
        golden.questions,
        {r["question_id"]: answer_from_record(r) for r in answer_records},
        {r["question_id"]: verdict_from_record(r) for r in verdict_records},
        {"answers": answer_meta, "verdicts": verdict_meta},
        labels=labels,
        title=args.title,
        rater=rater,
        human_rater=human,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")
    sys.stdout.write(f"wrote {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
