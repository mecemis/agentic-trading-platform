"""Unit tests for the venue session-state read model (equities E2.2).

Pins the payload the dashboard's session chip + delay badge consume.
Known 2026 NYSE facts: Mon 2026-07-13 regular session 13:30-20:00 UTC,
Sat 2026-07-11 closed, Fri 2026-11-27 early close 18:00 UTC.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from market_data_svc.market_session import build_session_state


@pytest.mark.unit
def test_equity_open_during_rth() -> None:
    state = build_session_state("alpaca", datetime(2026, 7, 13, 15, 0, tzinfo=UTC))

    assert state["exchange"] == "alpaca"
    assert state["is_24_7"] is False
    assert state["state"] == "open"
    assert state["session"] == {
        "trading_date": "2026-07-13",
        "open_at": "2026-07-13T13:30:00+00:00",
        "close_at": "2026-07-13T20:00:00+00:00",
        "is_early_close": False,
    }
    assert state["data_delay_minutes"] == 16.0


@pytest.mark.unit
def test_equity_closed_weekend_points_to_monday_open() -> None:
    state = build_session_state("alpaca", datetime(2026, 7, 11, 15, 0, tzinfo=UTC))

    assert state["state"] == "closed"
    assert state["session"] is None, "Saturday has no session"
    assert state["previous_session_close"] == "2026-07-10T20:00:00+00:00"
    assert state["next_session_open"] == "2026-07-13T13:30:00+00:00"


@pytest.mark.unit
def test_equity_early_close_day_is_flagged() -> None:
    # Day after Thanksgiving 2026 — 13:00 EST close = 18:00 UTC.
    state = build_session_state("alpaca", datetime(2026, 11, 27, 15, 0, tzinfo=UTC))

    assert state["state"] == "open"
    assert state["session"] is not None
    assert state["session"]["is_early_close"] is True
    assert state["session"]["close_at"] == "2026-11-27T18:00:00+00:00"


@pytest.mark.unit
def test_equity_premarket_is_closed_with_todays_session_visible() -> None:
    state = build_session_state("alpaca", datetime(2026, 7, 13, 12, 0, tzinfo=UTC))

    assert state["state"] == "closed"
    assert state["session"] is not None, "today's session bounds shown before the open"
    assert state["next_session_open"] == "2026-07-13T13:30:00+00:00"


@pytest.mark.unit
def test_crypto_is_always_open_with_zero_delay() -> None:
    at = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)  # Saturday — irrelevant
    state = build_session_state("binance", at)

    assert state["is_24_7"] is True
    assert state["state"] == "open"
    assert state["data_delay_minutes"] == 0.0
    # Freshness anchors degrade to "now" for continuous venues.
    assert state["previous_session_close"] == at.isoformat()
    assert state["next_session_open"] == at.isoformat()
