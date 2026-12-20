"""The answer report: quality rates with intervals, refusals, citations, verbosity and judge agreement."""

from __future__ import annotations

import pytest
from platform_rag.answer import Answer
from platform_rag.answer_report import render_answer_report
from platform_rag.golden import GoldenQuestion
from platform_rag.judge import Verdict
from platform_rag.labeling import Label

pytestmark = pytest.mark.unit


def _q(qid: str, kind: str = "answerable", origin: str = "llm", lang: str = "en") -> GoldenQuestion:
    gold = frozenset() if kind == "unanswerable" else frozenset({"g"})
    return GoldenQuestion(qid, "?", lang, "concept", gold, "m", True, kind=kind, origin=origin, reference="R")


def _a(
    qid: str, text: str = "answer", refused: bool = False, cites: tuple[str, ...] = ("g",), bad: tuple[str, ...] = ()
) -> Answer:
    return Answer(qid, text, cites, bad, refused, ("g",), ("g",), "gen")


QUESTIONS = [_q("q1"), _q("q2"), _q("q3", lang="tr"), _q("q4", kind="unanswerable"), _q("h1", origin="human")]
ANSWERS = {
    "q1": _a("q1", "short"),
    "q2": _a("q2", "a much longer answer text", cites=("x",), bad=("made-up",)),
    "q3": _a("q3", "Kaynaklar söylemiyor.", refused=True, cites=()),
    "q4": _a("q4", "Not covered.", refused=True, cites=()),
    "h1": _a("h1"),
}
VERDICTS = {
    "q1": Verdict("q1", "correct", "supported", "", "sonnet"),
    "q2": Verdict("q2", "incorrect", "unsupported", "", "sonnet"),
    "q3": Verdict("q3", "incorrect", None, "false refusal", "rule"),
    "q4": Verdict("q4", "correct", None, "correct refusal", "rule"),
    "h1": Verdict("h1", "partially_correct", "supported", "", "sonnet"),
}
META = {
    "answers": {"generator": "ollama:qwen", "prompt_sha": "abc"},
    "verdicts": {"judge": "cli:sonnet", "judge_sha": "def"},
}


def _report(labels: list[Label] | None = None) -> str:
    return render_answer_report(QUESTIONS, ANSWERS, VERDICTS, META, labels=labels or [])


def test_header_names_generator_judge_and_their_prompt_hashes() -> None:
    report = _report()

    assert "ollama:qwen" in report and "cli:sonnet" in report and "abc" in report and "def" in report


def test_refusal_rates_are_reported_side_by_side() -> None:
    report = _report()

    assert "| false refusal rate (answerable refused) | 1/4 |" in report
    assert "| unanswerable handled (refused or said so) | 1/1 |" in report


def test_citation_checks_count_invented_ids_and_gold_hits() -> None:
    report = _report()

    assert "| answers citing an id that was not retrieved | 1/3 |" in report
    assert "| answerable answers citing a gold document | 2/3 |" in report


def test_answer_length_is_reported_per_verdict_to_expose_verbosity_bias() -> None:
    report = _report()

    assert "## Answer length by correctness" in report
    assert "| incorrect |" in report


def test_agreement_section_appears_once_labels_exist() -> None:
    labels = [
        Label("q1", "correct", "supported"),
        Label("q2", "partially_correct", "unsupported"),
        Label("h1", "partially_correct", "supported"),
    ]

    report = _report(labels)

    assert "## Judge vs human" in report
    assert "correctness: n=3" in report
    assert "q2: human partially_correct, judge incorrect" in report


def test_without_labels_the_report_says_the_judge_is_uncalibrated() -> None:
    assert "not calibrated yet" in _report()


def test_a_model_rater_is_named_and_not_called_human() -> None:
    labels = [Label("q1", "correct", "supported"), Label("q2", "incorrect", "unsupported")]

    report = render_answer_report(QUESTIONS, ANSWERS, VERDICTS, META, labels=labels, rater="claude", human_rater=False)

    assert "## Judge vs claude (a model, not a human)" in report
    assert "not a calibration against human judgement" in report
    assert "q2: claude incorrect" not in report or "human" not in report.split("## Judge vs")[1]
