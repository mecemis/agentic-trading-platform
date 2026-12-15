"""Human labelling for judge calibration: blind to the judge, resumable, a fixed sample."""

from __future__ import annotations

import pytest
from platform_rag.answer import Answer
from platform_rag.golden import GoldenQuestion
from platform_rag.judge import Verdict
from platform_rag.labeling import Label, ask_label, calibration_sample

pytestmark = pytest.mark.unit


def _q(qid: str, origin: str = "llm", reference: str | None = "R.") -> GoldenQuestion:
    return GoldenQuestion(
        qid, f"{qid}?", "en", "concept", frozenset({"a"}), "m", True, origin=origin, reference=reference
    )


def _a(qid: str) -> Answer:
    return Answer(qid, "A.", (), (), False, ("a",), ("a",), "gen")


def _v(qid: str, judge: str = "sonnet") -> Verdict:
    return Verdict(qid, "correct", "supported", "r", judge)


def test_the_sample_holds_only_model_judged_answers_and_is_fixed_by_its_seed() -> None:
    questions = [_q(f"q{i}") for i in range(30)]
    verdicts = {f"q{i}": _v(f"q{i}", judge="rule" if i < 5 else "sonnet") for i in range(30)}

    first = calibration_sample(questions, verdicts, n=10, seed=3)

    assert len(first) == 10
    assert not {q.id for q in first} & {f"q{i}" for i in range(5)}
    assert first == calibration_sample(questions, verdicts, n=10, seed=3)


def test_the_sample_keeps_every_human_written_question() -> None:
    questions = [_q("h1", origin="human")] + [_q(f"q{i}") for i in range(30)]
    verdicts = {q.id: _v(q.id) for q in questions}

    assert "h1" in {q.id for q in calibration_sample(questions, verdicts, n=5, seed=0)}


def test_asking_shows_no_judge_verdict_and_maps_keys_to_classes() -> None:
    shown: list[str] = []
    replies = iter(["x", "p", "s"])  # an invalid key is asked again

    def ask(prompt: str) -> str:
        shown.append(prompt)
        return next(replies)

    label = ask_label(_q("q1"), _a("q1"), sources="SOURCES", ask=ask)

    assert label == Label("q1", "partially_correct", "supported")
    assert "SOURCES" in shown[0] and "R." in shown[0]
    assert all("sonnet" not in s for s in shown)


def test_without_a_reference_only_faithfulness_is_asked() -> None:
    replies = iter(["u"])

    label = ask_label(_q("q1", reference=None), _a("q1"), sources="S", ask=lambda prompt: next(replies))

    assert label == Label("q1", None, "unsupported")
