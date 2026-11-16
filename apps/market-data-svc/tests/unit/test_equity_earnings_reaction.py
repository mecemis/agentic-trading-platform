"""Whether a beat was worth anything.

A consensus number on its own says nothing: a company can beat four quarters
running and fall on three of them, which means the expectation was already in
the price. These pin the two decisions that make the summary trustworthy — how a
beat is counted, and which price window the reaction is measured over.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from market_data_svc.equity_calendar.history import (
    EarningsResult,
    parse_surprise_rows,
    summarize,
)

pytestmark = pytest.mark.unit


def _q(
    day: int,
    *,
    surprise: str | None = None,
    span: str | None = None,
) -> EarningsResult:
    return EarningsResult(
        symbol="TEST",
        report_date=date(2026, 5, day),
        surprise_pct=None if surprise is None else Decimal(surprise),
        move_span_pct=None if span is None else Decimal(span),
    )


def test_a_rounding_sized_surprise_is_in_line_not_a_beat() -> None:
    """Sub-cent rounding on a dollar of EPS is noise dressed as news; counting
    it as a beat would make "beat 4 of 4" mean nothing."""
    assert _q(1, surprise="0.3").beat is None
    assert _q(1, surprise="-0.4").beat is None
    assert _q(1, surprise="1.5").beat is True
    assert _q(1, surprise="-1.5").beat is False


def test_a_quarter_with_no_consensus_is_neither_beat_nor_miss() -> None:
    assert _q(1).beat is None
    summary = summarize("TEST", [_q(1)])
    assert (summary.beats, summary.misses, summary.in_line) == (0, 0, 0)
    assert summary.quarters == 1


def test_beating_and_falling_anyway_is_counted() -> None:
    # The cheapest available evidence that the expectation was already priced.
    quarters = [
        _q(1, surprise="10", span="-4.0"),
        _q(2, surprise="8", span="6.0"),
        _q(3, surprise="5", span="-1.0"),
        _q(4, surprise="-6", span="-9.0"),
    ]
    summary = summarize("TEST", quarters)
    assert (summary.beats, summary.misses) == (3, 1)
    assert summary.beat_and_fell == 2
    # Direction hit = surprise sign matched the move sign.
    assert summary.direction_hits == 2


def test_the_typical_move_is_a_median_not_a_mean() -> None:
    """One gap-down quarter must not define "typical" for a name that is
    usually quiet."""
    quarters = [
        _q(1, surprise="2", span="1.0"),
        _q(2, surprise="2", span="-2.0"),
        _q(3, surprise="2", span="3.0"),
        _q(4, surprise="2", span="-40.0"),
    ]
    summary = summarize("TEST", quarters)
    assert summary.median_abs_move_pct == Decimal("2.5")


def test_counts_and_moves_keep_separate_denominators() -> None:
    """A quarter can have a surprise with no bars (a young listing) or bars with
    no consensus. Sharing a denominator would make "3 of 4 beat" and "typical
    move" quietly describe different sets."""
    quarters = [_q(1, surprise="9", span="5.0"), _q(2, surprise="7"), _q(3, span="-3.0")]
    summary = summarize("TEST", quarters)
    assert summary.quarters == 3
    assert summary.beats == 2
    assert summary.measured_moves == 2


def test_an_empty_history_summarises_to_nothing_rather_than_zero() -> None:
    summary = summarize("TEST", [])
    assert summary.quarters == 0
    assert summary.median_abs_move_pct is None
    assert summary.avg_surprise_pct is None
    assert summary.last_report_date is None


def test_the_surprise_table_is_parsed_with_its_signs_intact() -> None:
    payload = {
        "data": {
            "earningsSurpriseTable": {
                "rows": [
                    {
                        "fiscalQtrEnd": "Jun 2026",
                        "dateReported": "8/6/2026",
                        "eps": -0.75,
                        "consensusForecast": "-0.66",
                        "percentageSurprise": "-13.64",
                    }
                ]
            }
        }
    }
    (result,) = parse_surprise_rows(payload, symbol="IMVT")
    assert result.report_date == date(2026, 8, 6)
    assert result.actual_eps == Decimal("-0.75")
    assert result.consensus_eps == Decimal("-0.66")
    assert result.surprise_pct == Decimal("-13.64")
    assert result.beat is False


def test_an_unknown_ticker_answers_empty_rather_than_raising() -> None:
    assert parse_surprise_rows({"data": None}, symbol="ZZZZ") == []


def test_a_quarter_without_a_report_date_is_dropped() -> None:
    # Without the date there is no price move to join, which is the only reason
    # the row is stored.
    payload = {"data": {"earningsSurpriseTable": {"rows": [{"dateReported": "", "eps": 1.0}]}}}
    assert parse_surprise_rows(payload, symbol="TEST") == []
