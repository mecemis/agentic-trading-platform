"""The answer judge: rules where the verdict is certain, a rubric-prompted model elsewhere."""

from __future__ import annotations

import pytest
from platform_llm.base import MockLLMClient
from platform_rag.answer import Answer
from platform_rag.golden import GoldenQuestion
from platform_rag.judge import Verdict, judge_answer, judge_hash, rule_verdict

pytestmark = pytest.mark.unit


def _q(kind: str = "answerable", reference: str | None = "Closing orders pass.") -> GoldenQuestion:
    gold = frozenset() if kind == "unanswerable" else frozenset({"risk.py::kill"})
    return GoldenQuestion(
        "q1", "Can I close during a kill switch?", "en", "concept", gold, "m", True, kind=kind, reference=reference
    )


def _a(text: str = "Yes, closes pass.", refused: bool = False) -> Answer:
    return Answer("q1", text, ("risk.py::kill",), (), refused, ("risk.py::kill",), ("risk.py::kill",), "gen")


def test_refusing_an_answerable_question_is_incorrect_without_asking_a_model() -> None:
    verdict = rule_verdict(_q(), _a("Not covered.", refused=True))

    assert verdict == Verdict("q1", "incorrect", None, "false refusal", "rule")


def test_refusing_an_unanswerable_question_is_correct() -> None:
    verdict = rule_verdict(_q("unanswerable", None), _a("Not covered.", refused=True))

    assert verdict is not None and verdict.correctness == "correct"


def test_a_non_refusal_goes_to_the_judge() -> None:
    assert rule_verdict(_q(), _a()) is None


async def test_the_judge_sees_reference_sources_and_answer_and_returns_classes() -> None:
    client = MockLLMClient(responses=[{"rationale": "Matches.", "correctness": "correct", "faithfulness": "supported"}])

    verdict = await judge_answer(client, "sonnet", _q(), _a(), sources="<source id='risk.py::kill'>text</source>")

    assert verdict == Verdict("q1", "correct", "supported", "Matches.", "sonnet")
    user = client.calls[0]["user"]
    assert "Closing orders pass." in user and "Yes, closes pass." in user and "risk.py::kill" in user


async def test_without_a_reference_only_faithfulness_is_judged() -> None:
    client = MockLLMClient(
        responses=[{"rationale": "Grounded.", "correctness": "correct", "faithfulness": "supported"}]
    )

    verdict = await judge_answer(client, "sonnet", _q(reference=None), _a(), sources="s")

    assert (verdict.correctness, verdict.faithfulness) == (None, "supported")


async def test_an_unanswerable_question_is_judged_on_whether_the_answer_admits_it() -> None:
    client = MockLLMClient(
        responses=[{"rationale": "Invents a Telegram bot.", "correctness": "incorrect", "faithfulness": "unsupported"}]
    )

    verdict = await judge_answer(client, "sonnet", _q("unanswerable", None), _a("Use /telegram."), sources="s")

    assert verdict.correctness == "incorrect"
    assert "does not cover" in client.calls[0]["user"]


def test_the_judge_hash_names_the_rubric() -> None:
    assert len(judge_hash()) == 12
