"""The advisor answers the golden set in the baseline's record format, so the same judge grades both."""

from __future__ import annotations

import pytest
from advisor_agent.golden_run import answer_record, run_golden
from advisor_agent.graph import AdvisorResult
from platform_rag.answer import Answer
from platform_rag.golden import GoldenQuestion

pytestmark = pytest.mark.unit


def _question(qid: str) -> GoldenQuestion:
    return GoldenQuestion(qid, f"question {qid}?", "en", "s", frozenset({"a"}), "m", True)


def test_a_corpus_answer_keeps_its_sources_under_the_question_id() -> None:
    answer = Answer("", "It rejects intents.", ("risk.py::kill",), (), False, ("risk.py::kill",), ("c1",), "qwen")
    result = AdvisorResult("q", "corpus", answer, ("router", "retrieve", "synthesize"))

    record = answer_record("d001", result, model="qwen")

    assert record.question_id == "d001" and record.chunk_ids == ("c1",) and record.text == "It rejects intents."


def test_asking_back_on_a_standalone_question_counts_as_a_failure() -> None:
    result = AdvisorResult("q", None, None, ("rewrite",), clarification="Which one?")

    record = answer_record("d002", result, model="qwen")

    assert record.error == "asked back: Which one?" and not record.refused


def test_a_decline_stays_a_refusal_so_the_rule_grades_it() -> None:
    declined = Answer("", "I cannot help with that.", (), (), True, (), (), "rule")
    result = AdvisorResult("q", "out_of_scope", declined, ("router", "decline"))

    record = answer_record("u001", result, model="qwen")

    assert record.refused and record.question_id == "u001" and record.error is None


def test_a_graph_error_without_an_answer_is_recorded() -> None:
    result = AdvisorResult("q", "corpus", None, ("router",), error="ResponseError: loop")

    assert answer_record("d003", result, model="qwen").error == "ResponseError: loop"


async def test_the_run_skips_answered_questions_and_reports_each_new_one() -> None:
    asked: list[str] = []

    async def ask(text: str) -> AdvisorResult:
        asked.append(text)
        return AdvisorResult(text, "corpus", Answer("", "A.", (), (), False, (), (), "qwen"), ("router",))

    kept: list[Answer] = []
    await run_golden([_question("a"), _question("b")], ask, model="qwen", done={"a"}, on_result=kept.append)

    assert asked == ["question b?"] and [a.question_id for a in kept] == ["b"]
