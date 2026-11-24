"""Integration tests for the candle-loader aggregation fallback (real TimescaleDB).

Proves the SQL the unit tests can't: time_bucket + first/last aggregation of
fine bars into coarse ones, the native-coverage trigger, and the dedup +
exchange contract inside the fallback path. Seeds per-run unique symbols
under exchange='itest' and cleans up afterwards.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from backtest_engine_svc.data.loader import fetch_candles_range_with_fallback
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_EXCHANGE = "itest"
_BASE = datetime(2025, 6, 1, 0, 0, tzinfo=UTC)

_INSERT_SQL = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count)
    VALUES
        (:exchange, :symbol, :interval, :open_time, :close_time,
         :open, :high, :low, :close, :volume, 1, 1)
    ON CONFLICT ON CONSTRAINT uq_candle DO NOTHING
    """
)


def _db_url() -> str:
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    )


@pytest.fixture()
def symbol() -> str:
    return f"AGTEST-{uuid.uuid4().hex[:8].upper()}"


@pytest.fixture()
async def sm(symbol: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(_db_url())
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.connect() as conn:
            exists = await conn.scalar(text("SELECT to_regclass('market_data.candles')"))
    except Exception as exc:  # pragma: no cover - infra not running
        await engine.dispose()
        pytest.skip(f"database unavailable: {exc}")
    if exists is None:
        await engine.dispose()
        pytest.skip("market_data.candles missing — run migrations first")
    yield maker
    async with maker() as s:
        await s.execute(
            text("DELETE FROM market_data.candles WHERE exchange = :ex AND symbol = :sym"),
            {"ex": _EXCHANGE, "sym": symbol},
        )
        await s.commit()
    await engine.dispose()


async def _seed_1m(session: AsyncSession, symbol: str, *, minutes: int, base_price: float = 100.0) -> None:
    """Seed one 1m bar per minute; price walks +1 per bar (Binance-style .999 close)."""
    for i in range(minutes):
        open_time = _BASE + timedelta(minutes=i)
        price = base_price + i
        await session.execute(
            _INSERT_SQL,
            {
                "exchange": _EXCHANGE,
                "symbol": symbol,
                "interval": "1m",
                "open_time": open_time,
                "close_time": open_time + timedelta(minutes=1) - timedelta(milliseconds=1),
                "open": price,
                "high": price + 0.5,
                "low": price - 0.5,
                "close": price + 0.25,
                "volume": 2,
            },
        )
    await session.commit()


@pytest.mark.asyncio
async def test_15m_without_native_rows_aggregates_from_1m(sm: async_sessionmaker[AsyncSession], symbol: str) -> None:
    async with sm() as session:
        await _seed_1m(session, symbol, minutes=45)  # exactly three 15m bars

        bars, fallback = await fetch_candles_range_with_fallback(
            session,
            symbol=symbol,
            interval="15m",
            start=_BASE,
            end=_BASE + timedelta(minutes=45),
            exchange=_EXCHANGE,
        )

    assert fallback == "1m"
    assert len(bars) == 3
    first = bars[0]
    # OHLCV of the first 15 source bars (prices 100..114).
    assert first["open"] == 100.0
    assert first["high"] == 114.5
    assert first["low"] == 99.5
    assert first["close"] == 114.25
    assert first["volume"] == 30.0
    # Bars are close_time-keyed and ascending.
    assert bars[0]["timestamp"] < bars[1]["timestamp"] < bars[2]["timestamp"]


@pytest.mark.asyncio
async def test_native_rows_win_when_coverage_is_sufficient(sm: async_sessionmaker[AsyncSession], symbol: str) -> None:
    async with sm() as session:
        # Seed native 5m bars covering the whole window (12/hour × 1h = 12).
        for i in range(12):
            open_time = _BASE + timedelta(minutes=5 * i)
            await session.execute(
                _INSERT_SQL,
                {
                    "exchange": _EXCHANGE,
                    "symbol": symbol,
                    "interval": "5m",
                    "open_time": open_time,
                    "close_time": open_time + timedelta(minutes=5) - timedelta(milliseconds=1),
                    "open": 200.0,
                    "high": 201.0,
                    "low": 199.0,
                    "close": 200.5,
                    "volume": 1,
                },
            )
        await session.commit()
        # Plus 1m rows that would give DIFFERENT numbers if wrongly used.
        await _seed_1m(session, symbol, minutes=60, base_price=500.0)

        bars, fallback = await fetch_candles_range_with_fallback(
            session,
            symbol=symbol,
            interval="5m",
            start=_BASE,
            end=_BASE + timedelta(hours=1),
            exchange=_EXCHANGE,
        )

    assert fallback is None
    assert len(bars) == 12
    assert bars[0]["open"] == 200.0  # native rows, not the 1m aggregate


@pytest.mark.asyncio
async def test_5m_underfilled_window_falls_back_to_1m(sm: async_sessionmaker[AsyncSession], symbol: str) -> None:
    async with sm() as session:
        # No native 5m at all (mirrors 5m history starting 2026-01-30).
        await _seed_1m(session, symbol, minutes=60)

        bars, fallback = await fetch_candles_range_with_fallback(
            session,
            symbol=symbol,
            interval="5m",
            start=_BASE,
            end=_BASE + timedelta(hours=1),
            exchange=_EXCHANGE,
        )

    assert fallback == "1m"
    assert len(bars) == 12
    assert bars[0]["volume"] == 10.0  # five 1m bars × volume 2
