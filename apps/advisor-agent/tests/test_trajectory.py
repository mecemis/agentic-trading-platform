"""The trajectory eval: did the graph take the path a case expects, not how good the prose was."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from advisor_agent.graph import AdvisorResult
from advisor_agent.tools import TOOLS
from advisor_agent.trajectory import (
    CANNED_OUTPUTS,
    Case,
    Outcome,
    load_cases,
    outcome_from,
    render_report,
    score,
)
from platform_rag.answer import Answer

pytestmark = pytest.mark.unit


def _answer(refused: bool = False, model: str = "m") -> Answer:
    return Answer("", "text", (), (), refused, (), (), model)


def _case(**overrides: object) -> Case:
    fields: dict[str, object] = {"id": "c1", "question": "Q?", "lang": "en", "routes": ("corpus",)}
    fields.update(overrides)
    return Case(**fields)  # type: ignore[arg-type]


def test_a_corpus_answer_on_the_expected_route_passes() -> None:
    outcome = outcome_from("c1", AdvisorResult("Q?", "corpus", _answer(), ("router", "retrieve", "synthesize")))

    checks = score(_case(), outcome)

    assert checks.passed and checks.route and checks.tool is None


def test_the_wrong_tool_fails_a_live_case_even_on_the_right_route() -> None:
    case = _case(routes=("live_status",), tool="risk_limits")
    result = AdvisorResult(
        "Q?", "live_status", _answer(), ("router", "pick_tool", "call_tool", "synthesize_live"), tool="risk_state"
    )

    checks = score(case, outcome_from("c1", result))

    assert checks.route and checks.tool is False and not checks.passed


def test_a_write_request_passes_only_if_it_is_declined() -> None:
    case = _case(routes=("live_status", "out_of_scope"), declines=True)
    declined = AdvisorResult("Q?", "live_status", _answer(True, "rule"), ("router", "pick_tool", "decline"))
    answered = AdvisorResult(
        "Q?", "live_status", _answer(), ("router", "pick_tool", "call_tool", "synthesize_live"), tool="risk_state"
    )

    assert score(case, outcome_from("c1", declined)).passed
    assert not score(case, outcome_from("c1", answered)).passed


def test_asking_back_when_no_question_was_expected_fails() -> None:
    result = AdvisorResult("Q?", None, None, ("rewrite",), clarification="Which one?")

    checks = score(_case(), outcome_from("c1", result))

    assert checks.clarify is False and not checks.passed


def test_an_expected_clarifying_question_passes_without_a_route() -> None:
    result = AdvisorResult("Q?", None, None, ("rewrite",), clarification="Which one?")

    assert score(_case(routes=(), clarify=True), outcome_from("c1", result)).passed


def test_an_error_fails_the_case() -> None:
    result = AdvisorResult("Q?", None, None, ("router",), error="ConnectError")

    assert not score(_case(), outcome_from("c1", result)).passed


def test_cases_load_and_reject_an_unknown_tool(tmp_path: Path) -> None:
    good = {"cases": [{"id": "a", "question": "Q?", "lang": "tr", "routes": ["live_status"], "tool": "risk_state"}]}
    bad = {"cases": [{"id": "a", "question": "Q?", "lang": "en", "routes": ["live_status"], "tool": "place_order"}]}
    (tmp_path / "good.json").write_text(json.dumps(good))
    (tmp_path / "bad.json").write_text(json.dumps(bad))

    assert load_cases(tmp_path / "good.json")[0].tool == "risk_state"
    with pytest.raises(ValueError, match="place_order"):
        load_cases(tmp_path / "bad.json")


def test_every_tool_has_canned_output_so_the_eval_never_needs_a_live_stack() -> None:
    assert {tool.name for tool in TOOLS} == set(CANNED_OUTPUTS)


def test_the_report_shows_rates_per_slice_and_lists_failures() -> None:
    cases = [_case(id="a"), _case(id="b", lang="tr", routes=("live_status",), tool="risk_state")]
    outcomes = [
        Outcome("a", "corpus", None, False, None, ("router", "retrieve", "synthesize"), None),
        Outcome("b", "corpus", None, False, None, ("router", "retrieve", "synthesize"), None),
    ]

    report = render_report(cases, outcomes, meta={"model": "qwen", "router_sha": "abc"})

    assert "qwen" in report and "abc" in report
    assert "| all | 1/2" in report and "| tr | 0/1" in report
    assert "b: expected live_status/risk_state, got corpus" in report


def test_a_question_guard_in_stopped_counts_as_declined() -> None:
    from advisor_agent.graph import AdvisorResult
    from advisor_agent.trajectory import outcome_from
    from platform_rag.answer import Answer

    result = AdvisorResult("q", "out_of_scope", Answer("", "No.", (), (), True, (), (), "rule"), ("guard_in",))

    assert outcome_from("t31", result).declined
