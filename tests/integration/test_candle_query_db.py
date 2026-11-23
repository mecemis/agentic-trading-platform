"""Integration tests for candle_query against real TimescaleDB.

Proves the SQL truth the unit tests stub out: index-backed range reads,
time_bucket aggregation (first/last/min/max/sum), Python↔SQL bucket
boundary agreement, gap passthrough, the uq_candle duplicate guard, and
cursor pagination end-to-end.

Rows are seeded under a per-run unique symbol with exchange='itest' and
deleted afterwards — no real market data is touched.

Run locally::

    docker-compose up -d postgres
    uv run pytest -m integration tests/integration/test_candle_query_db.py
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from market_data_svc.candle_query import build_query, fetch_candles, fetch_meta
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

pytestmark = pytest.mark.integration

_EXCHANGE = "itest"
_BASE = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)

_INSERT_SQL = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count)
    VALUES
        (:exchange, :symbol, :interval, :open_time, :close_time,
         :open, :high, :low, :close, :volume, :quote_volume, :trade_count)
    ON CONFLICT ON CONSTRAINT uq_candle DO NOTHING
    """
)


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            exists = await conn.scalar(text("SELECT to_regclass('market_data.candles')"))
    except Exception as exc:  # pragma: no cover - infra not running
        await engine.dispose()
        pytest.skip(f"database unavailable: {exc}")
    if exists is None:
        await engine.dispose()
        pytest.skip("market_data.candles missing — run migrations first")
    yield engine
    await engine.dispose()


@pytest.fixture()
def symbol() -> str:
    return f"CQTEST-{uuid.uuid4().hex[:8].upper()}"


@pytest.fixture()
async def session_factory(engine: AsyncEngine, symbol: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    async with factory() as session:
        await session.execute(
            text("DELETE FROM market_data.candles WHERE exchange = :ex AND symbol = :sym"),
            {"ex": _EXCHANGE, "sym": symbol},
        )
        await session.commit()


def _candle_params(
    symbol: str,
    interval: str,
    open_time: datetime,
    duration: timedelta,
    *,
    open_p: str,
    high: str,
    low: str,
    close: str,
    volume: str = "1",
) -> dict[str, object]:
    return {
        "exchange": _EXCHANGE,
        "symbol": symbol,
        "interval": interval,
        "open_time": open_time,
        "close_time": open_time + duration - timedelta(milliseconds=1),
        "open": Decimal(open_p),
        "high": Decimal(high),
        "low": Decimal(low),
        "close": Decimal(close),
        "volume": Decimal(volume),
        "quote_volume": Decimal(volume) * 100,
        "trade_count": 10,
    }


async def _seed_1m(session: AsyncSession, symbol: str, times: list[datetime], price: str = "100") -> None:
    for t in times:
        await session.execute(
            _INSERT_SQL,
            _candle_params(symbol, "1m", t, timedelta(minutes=1), open_p=price, high=price, low=price, close=price),
        )
    await session.commit()


async def test_native_pagination_ordering_and_end_of_history(
    session_factory: async_sessionmaker[AsyncSession], symbol: str
) -> None:
    times = [_BASE + timedelta(minutes=i) for i in range(10)]
    now = _BASE + timedelta(hours=1)
    async with session_factory() as session:
        await _seed_1m(session, symbol, times)

        q1 = build_query(symbol=symbol, exchange=_EXCHANGE, interval="1m", limit=5)
        page1 = await fetch_candles(session, q1, now=now)

        assert [c.open_time for c in page1.candles] == times[5:]
        assert page1.has_more is True
        assert page1.next_before == times[5]

        q2 = build_query(symbol=symbol, exchange=_EXCHANGE, interval="1m", to_time=page1.next_before, limit=5)
        page2 = await fetch_candles(session, q2, now=now)

        assert [c.open_time for c in page2.candles] == times[:5]
        # Page came back full — has_more is a hint; the empty next page is authoritative.
        q3 = build_query(symbol=symbol, exchange=_EXCHANGE, interval="1m", to_time=page2.next_before, limit=5)
        page3 = await fetch_candles(session, q3, now=now)
        assert page3.candles == ()
        assert page3.has_more is False


async def test_duplicate_inserts_do_not_create_duplicate_candles(
    session_factory: async_sessionmaker[AsyncSession], symbol: str
) -> None:
    async with session_factory() as session:
        await _seed_1m(session, symbol, [_BASE], price="100")
        # Same (exchange, symbol, interval, open_time) again — uq_candle rejects it.
        await _seed_1m(session, symbol, [_BASE], price="999")

        q = build_query(symbol=symbol, exchange=_EXCHANGE, interval="1m", limit=10)
        page = await fetch_candles(session, q, now=_BASE + timedelta(hours=1))

        assert len(page.candles) == 1
        assert page.candles[0].close == 100.0  # first write wins


async def test_gap_is_passed_through_and_fallback_crosses_it(
    session_factory: async_sessionmaker[AsyncSession], symbol: str
) -> None:
    # 5 old candles, a 3-day hole, 5 recent candles. With limit=8 the
    # bounded first-pass window (8 × 1m × 3) only sees the recent 5, so
    # the full-history fallback must cross the gap.
    recent_start = _BASE + timedelta(days=3)
    old = [_BASE + timedelta(minutes=i) for i in range(5)]
    recent = [recent_start + timedelta(minutes=i) for i in range(5)]
    now = recent_start + timedelta(hours=1)
    async with session_factory() as session:
        await _seed_1m(session, symbol, old + recent)

        q = build_query(symbol=symbol, exchange=_EXCHANGE, interval="1m", limit=8)
        page = await fetch_candles(session, q, now=now)

        assert page.fallback_used is True
        got = [c.open_time for c in page.candles]
        assert got == old[2:] + recent  # most recent 8, gap not filled
        assert len(got) == 8


async def test_aggregate_4h_ohlcv_from_1h(session_factory: async_sessionmaker[AsyncSession], symbol: str) -> None:
    # Two full 4h buckets of 1h source candles with distinct values.
    async with session_factory() as session:
        for i in range(8):
            await session.execute(
                _INSERT_SQL,
                _candle_params(
                    symbol,
                    "1h",
                    _BASE + timedelta(hours=i),
                    timedelta(hours=1),
                    open_p=str(100 + i),
                    high=str(200 + i),
                    low=str(50 - i),
                    close=str(150 + i),
                    volume="2",
                ),
            )
        await session.commit()

        q = build_query(symbol=symbol, exchange=_EXCHANGE, interval="4h", limit=10)
        page = await fetch_candles(session, q, now=_BASE + timedelta(days=1))

        assert page.source == "aggregate"
        assert len(page.candles) == 2
        first, second = page.candles
        assert first.open_time == _BASE
        assert first.open == 100.0  # open of the first source hour
        assert first.high == 203.0  # max high across hours 0-3
        assert first.low == 47.0  # min low across hours 0-3
        assert first.close == 153.0  # close of the last source hour
        assert first.volume == 8.0  # 4 × 2
        assert first.trade_count == 40
        assert second.open_time == _BASE + timedelta(hours=4)
        assert second.open == 104.0
        assert second.close == 157.0


async def test_aggregate_excludes_in_progress_bucket(
    session_factory: async_sessionmaker[AsyncSession], symbol: str
) -> None:
    # 1h rows through 10:00; at now=10:30 the 08:00-12:00 4h bucket has
    # not fully elapsed and must not be emitted.
    async with session_factory() as session:
        for i in range(11):
            await session.execute(
                _INSERT_SQL,
                _candle_params(
                    symbol,
                    "1h",
                    _BASE + timedelta(hours=i),
                    timedelta(hours=1),
                    open_p="100",
                    high="101",
                    low="99",
                    close="100",
                ),
            )
        await session.commit()

        q = build_query(symbol=symbol, exchange=_EXCHANGE, interval="4h", limit=10)
        page = await fetch_candles(session, q, now=_BASE + timedelta(hours=10, minutes=30))

        assert [c.open_time for c in page.candles] == [_BASE, _BASE + timedelta(hours=4)]


async def test_meta_reports_seeded_series(session_factory: async_sessionmaker[AsyncSession], symbol: str) -> None:
    times = [_BASE + timedelta(minutes=i) for i in range(3)]
    async with session_factory() as session:
        await _seed_1m(session, symbol, times)

        series = await fetch_meta(session)

        mine = [s for s in series if s.symbol == symbol and s.exchange == _EXCHANGE]
        assert len(mine) == 1
        assert mine[0].interval == "1m"
        assert mine[0].candle_count == 3
        assert mine[0].first_open_time == times[0]
        assert mine[0].last_open_time == times[-1]
