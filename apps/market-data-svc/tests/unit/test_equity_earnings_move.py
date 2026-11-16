"""Which price window a reported quarter is measured over.

The history does not say whether a company reported before the open or after the
close, and the difference is not cosmetic: ROST moved -0.3% on its report date
and +7.8% across the span, NVDA +1.3% and -0.5%. Measuring a single session
would attribute half of all reactions to the wrong day and look precise doing it.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from market_data_svc.equity_calendar.history import EarningsResult
from market_data_svc.equity_calendar.ingester import _with_move

pytestmark = pytest.mark.unit


def _result() -> EarningsResult:
    return EarningsResult(symbol="ROST", report_date=date(2026, 5, 21), surprise_pct=Decimal("18.82"))


def test_both_windows_are_measured() -> None:
    moved = _with_move(_result(), {"prev_close": 100.0, "close": 99.72, "next_close": 107.81})
    assert moved.move_session_pct is not None
    assert moved.move_span_pct is not None
    assert round(float(moved.move_session_pct), 2) == -0.28
    assert round(float(moved.move_span_pct), 2) == 7.81


def test_the_spanning_window_is_what_survives_an_after_close_report() -> None:
    # The session-only number would call this quarter a non-event.
    moved = _with_move(_result(), {"prev_close": 100.0, "close": 99.72, "next_close": 107.81})
    assert moved.move_session_pct is not None and abs(moved.move_session_pct) < 1
    assert moved.move_span_pct is not None and moved.move_span_pct > 7


def test_a_report_with_no_following_session_keeps_what_it_has() -> None:
    """The most recent report has no next bar yet; the session move is still
    real and must not be discarded with it."""
    moved = _with_move(_result(), {"prev_close": 100.0, "close": 104.0, "next_close": None})
    assert moved.move_session_pct == Decimal("4")
    assert moved.move_span_pct is None


def test_a_report_the_series_does_not_reach_stays_unmeasured() -> None:
    assert _with_move(_result(), None).move_span_pct is None


def test_a_zero_previous_close_is_refused_rather_than_dividing() -> None:
    assert _with_move(_result(), {"prev_close": 0, "close": 10.0, "next_close": 11.0}).move_span_pct is None
