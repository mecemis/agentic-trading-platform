"""Two answer runs over the same questions: paired differences with intervals, and where each one wins."""

from __future__ import annotations

import pytest
from platform_rag.compare import paired_scores, render_comparison
from platform_rag.golden import GoldenQuestion
from platform_rag.judge import Verdict

pytestmark = pytest.mark.unit


def _q(qid: str, lang: str = "en") -> GoldenQuestion:
    return GoldenQuestion(qid, "?", lang, "concept", frozenset({"g"}), "m", True, reference="R")


def _v(qid: str, correctness: str | None, faithfulness: str | None = "supported") -> Verdict:
    return Verdict(qid, correctness, faithfulness, "", "sonnet")


QUESTIONS = [_q("q1"), _q("q2"), _q("q3", lang="tr"), _q("q4")]
BASELINE = {
    "q1": _v("q1", "partially_correct"),
    "q2": _v("q2", "correct"),
    "q3": _v("q3", "incorrect", None),
    "q4": _v("q4", "correct"),
}
CANDIDATE = {
    "q1": _v("q1", "correct"),
    "q2": _v("q2", "correct", "unsupported"),
    "q3": _v("q3", "correct"),
}


def test_only_questions_graded_in_both_runs_are_paired() -> None:
    candidate, baseline = paired_scores(QUESTIONS, CANDIDATE, BASELINE, lambda v: v.correctness == "correct")

    assert (candidate, baseline) == ([1.0, 1.0, 1.0], [0.0, 1.0, 0.0])


def test_faithfulness_pairs_only_answers_both_runs_gave() -> None:
    candidate, baseline = paired_scores(
        QUESTIONS, CANDIDATE, BASELINE, lambda v: v.faithfulness == "supported", needs="faithfulness"
    )

    assert (candidate, baseline) == ([1.0, 0.0], [1.0, 1.0])


def test_the_report_shows_differences_with_intervals_and_the_win_loss_count() -> None:
    report = render_comparison(QUESTIONS, CANDIDATE, BASELINE, names=("advisor", "baseline"))

    assert "| all | 3 | 1.00 | 0.33 | +0.67 [" in report
    assert "advisor better on 2, worse on 0, same on 1" in report
    assert "| tr | 1 |" in report
