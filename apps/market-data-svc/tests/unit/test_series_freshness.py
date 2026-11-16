"""Unit tests for session-aware series freshness (equities roadmap E1.6).

Pins the /candles/meta freshness contract:

* crypto (24/7): plain wall-clock staleness vs 2×interval + 2 min;
* equity intraday: staleness stops accruing at the session close —
  a series whose last bar reaches Friday's close is FRESH all weekend,
  while a pipeline that died mid-week stays stale across the weekend;
* equity daily: one bar per *finalized* session is the expectation —
  Friday's bar keeps the series fresh through Monday's whole session
  (no weekend false alarm) and it turns stale only once Monday's close
  + finalize grace has passed without Monday's bar;
* unknown intervals get an age but no verdict (stale=None).

Known 2026 NYSE facts reused from the adapter tests: Mon 2026-07-13 and
Fri 2026-07-10 are regular sessions (13:30-20:00 UTC), Sat 2026-07-11 is
closed.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from market_data_svc.candle_query import SeriesCoverage, evaluate_series_freshness


def _coverage(exchange: str, interval: str, last_open: datetime) -> SeriesCoverage:
    return SeriesCoverage(
        exchange=exchange,
        symbol="AAPL" if exchange == "alpaca" else "BTC-USDT",
        interval=interval,
        first_open_time=datetime(2026, 1, 2, tzinfo=UTC),
        last_open_time=last_open,
        candle_count=1000,
    )


# ----------------------------------------------------------------------
# Crypto (24/7) — plain wall-clock behavior preserved
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_crypto_recent_series_is_fresh() -> None:
    now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
    coverage = _coverage("binance", "1m", last_open=datetime(2026, 7, 13, 14, 58, 30, tzinfo=UTC))

    freshness = evaluate_series_freshness(coverage, now=now)

    assert freshness.stale is False
    assert freshness.staleness_seconds == pytest.approx(30.0)


@pytest.mark.unit
def test_crypto_dead_pipeline_is_stale() -> None:
    now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
    coverage = _coverage("binance", "1m", last_open=datetime(2026, 7, 13, 14, 0, tzinfo=UTC))

    freshness = evaluate_series_freshness(coverage, now=now)

    assert freshness.stale is True
    assert freshness.staleness_seconds == pytest.approx(59 * 60)


# ----------------------------------------------------------------------
# Equity intraday — closure accrues no staleness
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_equity_hourly_fresh_all_weekend() -> None:
    # Last 1h bar t=19:00Z Friday ends exactly at the 20:00Z close.
    saturday = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)
    coverage = _coverage("alpaca", "1h", last_open=datetime(2026, 7, 10, 19, 0, tzinfo=UTC))

    freshness = evaluate_series_freshness(coverage, now=saturday)

    assert freshness.stale is False
    assert freshness.staleness_seconds == 0.0


@pytest.mark.unit
def test_equity_hourly_midweek_death_stays_stale_on_weekend() -> None:
    # Pipeline died Wednesday: staleness = Friday close − Wednesday 18:00Z.
    saturday = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)
    coverage = _coverage("alpaca", "1h", last_open=datetime(2026, 7, 8, 17, 0, tzinfo=UTC))

    freshness = evaluate_series_freshness(coverage, now=saturday)

    assert freshness.stale is True
    expected = (datetime(2026, 7, 10, 20, 0, tzinfo=UTC) - datetime(2026, 7, 8, 18, 0, tzinfo=UTC)).total_seconds()
    assert freshness.staleness_seconds == pytest.approx(expected)


@pytest.mark.unit
def test_equity_hourly_normal_sip_lag_during_rth_is_fresh() -> None:
    # 15:00Z Monday with the 13:00Z bar stored (14:00Z bar still inside
    # the SIP delay window) — ~1h behind, inside the 2h+20m budget.
    now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
    coverage = _coverage("alpaca", "1h", last_open=datetime(2026, 7, 13, 13, 0, tzinfo=UTC))

    freshness = evaluate_series_freshness(coverage, now=now)

    assert freshness.stale is False
    assert freshness.staleness_seconds == pytest.approx(3600.0)


# ----------------------------------------------------------------------
# Equity daily — judged per finalized session
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_equity_daily_friday_bar_fresh_through_monday_session() -> None:
    friday_bar = datetime(2026, 7, 10, 4, 0, tzinfo=UTC)  # midnight ET
    coverage = _coverage("alpaca", "1d", last_open=friday_bar)

    # Monday premarket and mid-session: Monday isn't finalized yet, so
    # Friday's bar satisfies the expectation — NO weekend false alarm.
    for at in (datetime(2026, 7, 13, 12, 0, tzinfo=UTC), datetime(2026, 7, 13, 15, 0, tzinfo=UTC)):
        freshness = evaluate_series_freshness(coverage, now=at)
        assert freshness.stale is False, at
        assert freshness.staleness_seconds == 0.0


@pytest.mark.unit
def test_equity_daily_missing_bar_after_close_plus_grace_is_stale() -> None:
    friday_bar = datetime(2026, 7, 10, 4, 0, tzinfo=UTC)
    coverage = _coverage("alpaca", "1d", last_open=friday_bar)

    # 21:00Z Monday: close (20:00Z) + 40 min grace has passed — Monday's
    # daily bar is now expected; staleness = Mon close − Fri close.
    late_monday = datetime(2026, 7, 13, 21, 0, tzinfo=UTC)
    freshness = evaluate_series_freshness(coverage, now=late_monday)

    assert freshness.stale is True
    expected = (datetime(2026, 7, 13, 20, 0, tzinfo=UTC) - datetime(2026, 7, 10, 20, 0, tzinfo=UTC)).total_seconds()
    assert freshness.staleness_seconds == pytest.approx(expected)


@pytest.mark.unit
def test_equity_daily_todays_bar_is_fresh_after_close() -> None:
    monday_bar = datetime(2026, 7, 13, 4, 0, tzinfo=UTC)
    coverage = _coverage("alpaca", "1d", last_open=monday_bar)

    freshness = evaluate_series_freshness(coverage, now=datetime(2026, 7, 13, 21, 0, tzinfo=UTC))

    assert freshness.stale is False
    assert freshness.staleness_seconds == 0.0


# ----------------------------------------------------------------------
# Unknown interval — age reported, verdict withheld
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_unknown_interval_has_no_verdict() -> None:
    now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
    coverage = _coverage("binance", "3h", last_open=datetime(2026, 7, 13, 12, 0, tzinfo=UTC))

    freshness = evaluate_series_freshness(coverage, now=now)

    assert freshness.stale is None
    assert freshness.staleness_seconds == pytest.approx(3 * 3600)
