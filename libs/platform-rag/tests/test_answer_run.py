"""Answer and judge runs: resumable, rules before the model, records stored as JSON."""

from __future__ import annotations

from pathlib import Path

import pytest
from platform_llm.base import MockLLMClient
from platform_rag.answer import Answer
from platform_rag.answer_run import load_records, run_answers, run_judgements, save_records
from platform_rag.golden import GoldenQuestion
from platform_rag.retrieval import Hit
from rag_fakes import chunk

pytestmark = pytest.mark.unit

KILL = chunk("risk.py::kill", "Closing orders pass during a kill switch.")


def _q(qid: str, kind: str = "answerable") -> GoldenQuestion:
    gold = frozenset() if kind == "unanswerable" else frozenset({"risk.py::kill"})
    return GoldenQuestion(
        qid, f"question {qid}?", "en", "concept", gold, "m", True, kind=kind, reference="Closes pass."
    )


async def test_answers_skip_questions_already_answered() -> None:
    client = MockLLMClient(responses=[{"answer": "A2", "citations": ["risk.py::kill"], "refused": False}])

    answers = await run_answers([_q("q1"), _q("q2")], lambda text: [Hit(KILL, 1.0)], client, "gen", done={"q1"})

    assert [a.question_id for a in answers] == ["q2"]
    assert answers[0].citations == ("risk.py::kill",)


async def test_judgements_use_rules_for_refusals_and_the_model_for_the_rest() -> None:
    answers = {
        "q1": Answer("q1", "Not covered.", (), (), True, ("risk.py::kill",), ("risk.py::kill",), "gen"),
        "q2": Answer(
            "q2", "Closes pass.", ("risk.py::kill",), (), False, ("risk.py::kill",), ("risk.py::kill",), "gen"
        ),
    }
    client = MockLLMClient(responses=[{"rationale": "ok", "correctness": "correct", "faithfulness": "supported"}])

    verdicts = await run_judgements([_q("q1"), _q("q2")], answers, {KILL.chunk_id: KILL}, client, "judge", done=set())

    assert [(v.question_id, v.judge, v.correctness) for v in verdicts] == [
        ("q1", "rule", "incorrect"),
        ("q2", "judge", "correct"),
    ]
    assert "Closing orders pass" in client.calls[0]["user"]


def test_records_round_trip_with_their_metadata(tmp_path: Path) -> None:
    path = tmp_path / "answers.json"
    answer = Answer("q1", "A", ("x",), (), False, ("x",), ("x~0",), "gen")

    save_records(path, {"model": "gen"}, [answer])
    meta, records = load_records(path)

    assert meta == {"model": "gen"}
    assert records == [{**records[0], "question_id": "q1", "citations": ["x"]}]


class FailingClient:
    """Raises on the first call, answers on the next."""

    def __init__(self) -> None:
        self.calls = 0

    async def structured_call(self, **kwargs: object) -> object:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("prediction aborted, token repeat limit reached")
        from platform_llm.base import LLMResult

        return LLMResult(data={"answer": "A", "citations": [], "refused": False}, model_id="gen")


async def test_a_failed_generation_is_recorded_and_the_run_goes_on() -> None:
    answers = await run_answers([_q("q1"), _q("q2")], lambda text: [Hit(KILL, 1.0)], FailingClient(), "gen", done=set())  # type: ignore[arg-type]

    assert [(a.question_id, a.error is not None) for a in answers] == [("q1", True), ("q2", False)]
    assert "repeat limit" in (answers[0].error or "")


async def test_a_failed_generation_is_judged_incorrect_by_rule() -> None:
    failed = Answer("q1", "", (), (), False, ("risk.py::kill",), ("risk.py::kill",), "gen", error="boom")
    client = MockLLMClient(responses=[])

    verdicts = await run_judgements([_q("q1")], {"q1": failed}, {KILL.chunk_id: KILL}, client, "judge", done=set())

    assert [(v.judge, v.correctness, v.rationale) for v in verdicts] == [("rule", "incorrect", "generation failed")]


async def test_a_model_call_limit_stops_the_judge_but_rule_verdicts_are_free() -> None:
    refused = Answer("q1", "", (), (), True, (), (), "gen")
    answered = {qid: Answer(qid, "Closes pass.", (), (), False, (), (KILL.chunk_id,), "gen") for qid in ("q2", "q3")}
    verdict = {"rationale": "ok", "correctness": "correct", "faithfulness": "supported"}
    client = MockLLMClient(responses=[verdict, verdict])

    verdicts = await run_judgements(
        [_q("q1"), _q("q2"), _q("q3")],
        {"q1": refused, **answered},
        {KILL.chunk_id: KILL},
        client,
        "judge",
        done=set(),
        max_model_calls=1,
    )

    assert [(v.question_id, v.judge) for v in verdicts] == [("q1", "rule"), ("q2", "judge")]
