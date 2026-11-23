"""Unit tests for the equity research data/cost foundations (E3.3/E3.4/E3.6).

Pins three contracts:

* the loader NEVER aggregation-falls-back for session-gapped exchanges —
  equity native 1d rows cover only trading days (~69% of calendar days),
  which the calendar-day coverage check would misread as a gap and then
  silently serve UTC-day aggregates of RTH-only hourly bars;
* daily-bar warmups count TRADING days, not wall-clock days;
* equity venues get the $0-commission cost preset, crypto keeps the
  engine defaults untouched.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from backtest_engine_svc.costs import (
    EQUITY_FEE_RATE_BPS,
    EQUITY_SLIPPAGE_BPS,
    cost_overrides_for,
)
from backtest_engine_svc.data.loader import (
    fetch_candles_range_with_fallback,
    session_lookback_start,
)


class _Result:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)


class _Row:
    def __init__(self, ts: datetime) -> None:
        self.close_time = ts
        self.open = self.high = self.low = self.close = 100.0
        self.volume = 1.0


class FakeDb:
    """Records every executed statement; returns a scripted thin result."""

    def __init__(self, native_rows: int) -> None:
        self.calls = 0
        self._native_rows = native_rows

    async def execute(self, statement, params=None):  # noqa: ANN001, ANN201
        self.calls += 1
        rows = [_Row(datetime(2026, 7, 1 + i % 27, 20, 0, tzinfo=UTC)) for i in range(self._native_rows)]
        return _Result(rows)


@pytest.mark.unit
@pytest.mark.asyncio
class TestNoAggregationForEquities:
    async def test_equity_1d_underfill_does_not_aggregate(self) -> None:
        # 20 native daily bars over a 31-day window ≈ 65% coverage — far
        # below the 90% threshold that triggers crypto fallback.
        db = FakeDb(native_rows=20)
        candles, fallback = await fetch_candles_range_with_fallback(
            db,  # type: ignore[arg-type]
            symbol="AAPL",
            interval="1d",
            start=datetime(2026, 6, 14, tzinfo=UTC),
            end=datetime(2026, 7, 15, tzinfo=UTC),
            exchange="alpaca",
        )
        assert fallback is None
        assert db.calls == 1, "no second (aggregate) query may run for equity venues"
        assert len(candles) == 20

    async def test_adjusted_research_store_is_equity_like(self) -> None:
        db = FakeDb(native_rows=5)
        _, fallback = await fetch_candles_range_with_fallback(
            db,  # type: ignore[arg-type]
            symbol="AAPL",
            interval="1d",
            start=datetime(2026, 6, 14, tzinfo=UTC),
            end=datetime(2026, 7, 15, tzinfo=UTC),
            exchange="alpaca_adj",
        )
        assert fallback is None
        assert db.calls == 1

    async def test_crypto_underfill_still_falls_back(self) -> None:
        db = FakeDb(native_rows=5)
        _, _ = await fetch_candles_range_with_fallback(
            db,  # type: ignore[arg-type]
            symbol="BTC-USDT",
            interval="1d",
            start=datetime(2026, 6, 14, tzinfo=UTC),
            end=datetime(2026, 7, 15, tzinfo=UTC),
            exchange="binance",
        )
        assert db.calls == 2, "crypto keeps the aggregation fallback"


@pytest.mark.unit
class TestSessionLookback:
    def test_equity_lookback_counts_trading_days(self) -> None:
        # Mon 2026-07-13 15:00Z; 5 trading days back skips the weekend:
        # Fri 10, Thu 9, Wed 8, Tue 7, Mon 6 July → start at Mon 6 open.
        now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
        start = session_lookback_start("alpaca", sessions=5, now=now)
        assert start == datetime(2026, 7, 6, 13, 30, tzinfo=UTC)

    def test_equity_lookback_skips_holidays(self) -> None:
        # 2026-07-03 (Fri) is the observed Independence Day holiday: from
        # Mon 2026-07-06, 1 session back must land on Thu 2026-07-02.
        now = datetime(2026, 7, 6, 15, 0, tzinfo=UTC)
        start = session_lookback_start("alpaca", sessions=1, now=now)
        assert start == datetime(2026, 7, 2, 13, 30, tzinfo=UTC)

    def test_crypto_lookback_is_plain_days(self) -> None:
        now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
        assert session_lookback_start("binance", sessions=5, now=now) == datetime(2026, 7, 8, 15, 0, tzinfo=UTC)


@pytest.mark.unit
class TestEquityCostPreset:
    def test_equity_venues_get_the_preset(self) -> None:
        for exchange in ("alpaca", "alpaca_adj"):
            overrides = cost_overrides_for(exchange)
            assert overrides == {
                "fee_rate_bps": EQUITY_FEE_RATE_BPS,
                "slippage_bps": EQUITY_SLIPPAGE_BPS,
            }

    def test_crypto_keeps_engine_defaults(self) -> None:
        assert cost_overrides_for("binance") == {}
        assert cost_overrides_for("binance_spot") == {}

    def test_equity_round_trip_is_an_order_cheaper_than_crypto(self) -> None:
        equity_rt = 2 * (EQUITY_FEE_RATE_BPS + EQUITY_SLIPPAGE_BPS)
        crypto_rt = 2 * (10.0 + 5.0)  # engine defaults
        assert equity_rt < crypto_rt / 5, "H0 inputs must reflect the cheaper venue"
