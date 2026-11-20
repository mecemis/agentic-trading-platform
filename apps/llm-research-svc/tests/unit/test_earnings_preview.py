"""The earnings preview asks the answerable question.

"Will they beat" is unanswerable and a model asked it will guess. What can be
answered from the supplied data is whether beating would even help: a company
that beat three of four quarters and fell on two of them has an expectation
problem, not an execution one. These pin that the prompt carries the facts that
distinction rests on, and that the contract cannot express a trade.
"""

from __future__ import annotations

import pytest
from llm_research_svc.earnings_analysis.analyzer import build_prompt
from llm_research_svc.earnings_analysis.context import EarningsContext
from llm_research_svc.earnings_analysis.models import EarningsPreview

pytestmark = pytest.mark.unit


def _event(**over: object) -> dict:
    base = {
        "symbol": "WMT",
        "name": "Walmart Inc.",
        "report_date": "2026-08-20",
        "session": "pre",
        "fiscal_quarter_ending": "Jul/2026",
        "eps_forecast": "0.73",
        "estimate_count": 13,
        "last_year_eps": "0.68",
        "last_year_report_date": "2025-08-21",
        "market_cap": "909608447417",
        "sector": "consumer_staples",
        "industry": None,
        "days_to_cover": "1.4",
        "quarters": 4,
        "beats": 3,
        "misses": 1,
        "beat_and_fell": 2,
        "median_abs_move_pct": "5.1",
        "measured_moves": 4,
    }
    base.update(over)
    return base


def _context(**over: object) -> EarningsContext:
    quarters = (
        {
            "fiscal_quarter_end": "Apr 2026",
            "report_date": "2026-05-21",
            "consensus_eps": "0.65",
            "actual_eps": "0.66",
            "surprise_pct": "1.54",
            "move_session_pct": "-7.27",
            "move_span_pct": "-8.09",
        },
    )
    fields = {
        "symbol": "WMT",
        "event": _event(),
        "quarters": quarters,
        "news": (),
        "generated_at": "2026-08-20T12:00:00Z",
    }
    fields.update(over)
    return EarningsContext(**fields)  # type: ignore[arg-type]


def test_the_prompt_states_how_often_beating_did_not_help() -> None:
    prompt = build_prompt(_context())
    assert "beat AND fell anyway in 2" in prompt
    assert "beat 3 of 4" in prompt


def test_the_prompt_carries_the_typical_move_as_the_scale_of_the_event() -> None:
    assert "typical (median absolute) move around the report 5.1%" in build_prompt(_context())


def test_a_missing_consensus_is_described_as_absent_not_as_zero() -> None:
    prompt = build_prompt(_context(event=_event(eps_forecast=None, estimate_count=None)))
    assert "no consensus stored" in prompt
    assert "nobody covers this company" in prompt


def test_an_unknown_reporting_time_is_flagged_as_unknown() -> None:
    # Before-open and after-close put the reaction on different sessions; the
    # model must not be handed a guess as though it were a fact.
    prompt = build_prompt(_context(event=_event(session="unknown")))
    assert "NOT STATED by the source" in prompt


def test_after_close_reporting_says_the_reaction_lands_next_session() -> None:
    assert "NEXT session" in build_prompt(_context(event=_event(session="post")))


def test_a_quarter_whose_two_windows_disagree_shows_both() -> None:
    """ROST-style: barely moved on the report day, moved hard across the span,
    because it reported after the close. Both numbers are shown so the model
    cannot mistake the quiet one for the whole reaction."""
    rost = (
        {
            "fiscal_quarter_end": "Apr 2026",
            "report_date": "2026-05-21",
            "consensus_eps": "1.70",
            "actual_eps": "2.02",
            "surprise_pct": "18.82",
            "move_session_pct": "-0.28",
            "move_span_pct": "7.81",
        },
    )
    prompt = build_prompt(_context(quarters=rost))
    assert "move around the report 7.8%" in prompt
    assert "report-day move alone: -0.3%" in prompt


def test_windows_that_agree_are_not_cluttered_with_a_second_number() -> None:
    # WMT reported pre-open: -7.3% on the day, -8.1% across the span. Showing
    # both would imply a distinction that is not there.
    assert "report-day move alone" not in build_prompt(_context())


def test_no_stored_history_is_stated_rather_than_left_blank() -> None:
    prompt = build_prompt(_context(quarters=()))
    assert "REPORTED HISTORY: none stored" in prompt
    assert "whether a beat helps this name is unknown" in prompt


def test_absent_headlines_are_stated_plainly() -> None:
    assert "RECENT HEADLINES: none stored" in build_prompt(_context())


def test_numbers_are_rendered_without_separators() -> None:
    # "909,608,447,417" has come back from smaller models as 909.608.
    assert "909608447417" in build_prompt(_context())
    assert "909,608,447,417" not in build_prompt(_context())


def test_the_contract_cannot_express_a_trade() -> None:
    """The line between research and advice is enforced by the schema, not by
    asking the model nicely."""
    fields = set(EarningsPreview.model_fields)
    for forbidden in ("entry", "exit", "stop_loss", "take_profit", "target_price", "position_size", "action"):
        assert forbidden not in fields


def test_unknown_values_are_valid_answers() -> None:
    preview = EarningsPreview.model_validate(
        {
            "symbol": "WMT",
            "expectation_status": "unclear",
            "surprise_sensitivity": "unknown",
            "conviction": "insufficient",
            "expectation_read": "Thin coverage; the estimate rests on two analysts.",
        }
    )
    assert preview.expectation_status.value == "unclear"
    assert preview.disclaimer


def test_a_failure_without_a_message_still_says_something() -> None:
    """TimeoutError carries no text, so the obvious f-string renders
    "analysis failed: " with nothing after it — which reads as a broken service
    rather than as a slow backend."""
    from llm_research_svc.earnings_analysis.api import _describe

    assert _describe(TimeoutError()) == "TimeoutError (no message)"
    assert _describe(RuntimeError("  ")) == "RuntimeError (no message)"
    assert _describe(RuntimeError("model unavailable")) == "model unavailable"


def test_the_claude_cli_gets_a_budget_of_its_own() -> None:
    """It is an agent process, not an API call: a real prompt measured 85-93s on
    this node against the generic 120s budget."""
    from llm_research_svc.config import LLMResearchSettings

    settings = LLMResearchSettings()
    assert settings.claude_cli_timeout_s > settings.llm_timeout_s
