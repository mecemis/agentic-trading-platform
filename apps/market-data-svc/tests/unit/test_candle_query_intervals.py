"""Interval-serving config for the candle query (esp. the new 30m aggregate).

Pure, DB-free: pins how each chart interval is served and that 30m derives from
the live-ingested 5m on aligned 30-minute buckets — the guarantee the dashboard
and chart-bot both rely on for a current 30m chart without a native backfill.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.candle_query import (
    SUPPORTED_INTERVALS,
    CandleQueryError,
    build_query,
    interval_spec_for,
    resolve_window,
)


def test_30m_is_served_as_aggregate_from_5m() -> None:
    spec = SUPPORTED_INTERVALS["30m"]
    assert spec.source_interval == "5m"
    assert spec.duration == timedelta(minutes=30)


def test_build_query_accepts_30m() -> None:
    query = build_query(symbol="BTC-USDT", exchange="binance", interval="30m")
    assert query.interval == "30m"


def test_unknown_interval_still_rejected() -> None:
    with pytest.raises(CandleQueryError):
        build_query(symbol="BTC-USDT", exchange="binance", interval="45m")


def test_30m_window_floors_to_aligned_bucket() -> None:
    # 09:47 → last complete 30m bucket boundary is 09:30 (aggregate mode only
    # emits fully-elapsed buckets).
    now = datetime(2026, 7, 12, 9, 47, tzinfo=UTC)
    query = build_query(symbol="BTC-USDT", exchange="binance", interval="30m")
    window = resolve_window(query, now=now)
    assert window is not None
    assert window.to_time == datetime(2026, 7, 12, 9, 30, tzinfo=UTC)


# ----------------------------------------------------------------------
# Venue-aware interval serving (equities roadmap E2.3)
# ----------------------------------------------------------------------


def test_equity_1d_is_served_natively() -> None:
    # Crypto 1d aggregates from 1h; equity 1d must serve the stored
    # session-close daily bars (UTC-day buckets over RTH-only 1h bars
    # would diverge from the official daily).
    spec = interval_spec_for("alpaca", "1d")
    assert spec.source_interval is None
    assert spec.duration == timedelta(days=1)


def test_crypto_1d_still_aggregates_from_1h() -> None:
    spec = interval_spec_for("binance", "1d")
    assert spec.source_interval == "1h"


def test_equity_non_overridden_intervals_fall_through() -> None:
    assert interval_spec_for("alpaca", "1h") == SUPPORTED_INTERVALS["1h"]
    assert interval_spec_for("alpaca", "30m") == SUPPORTED_INTERVALS["30m"]


def test_equity_1d_window_does_not_floor_to_utc_day() -> None:
    # Native mode: the upper bound stays the cutoff instant, not a
    # floored UTC-day bucket boundary (aggregate-mode behavior).
    now = datetime(2026, 7, 13, 21, 7, tzinfo=UTC)
    query = build_query(symbol="AAPL", exchange="alpaca", interval="1d")
    window = resolve_window(query, now=now)
    assert window is not None
    assert window.to_time == now
