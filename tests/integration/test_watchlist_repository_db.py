"""Integration tests for the watchlist repository against real TimescaleDB.

Proves the SQL truth the unit tests fake out: the latest-candle lookup,
the cursor-bounded price-window aggregate (max/min/last), the
uq_watchlist_owner_pair idempotency guard, entry-price immutability under
update_tracking, and the GREATEST/LEAST convergence of out-of-order
refresh writes.

Rows are seeded under a per-run unique symbol with exchange='itest' and a
per-run owner, and deleted afterwards — no real market data is touched.

Run locally::

    docker-compose up -d postgres
    uv run pytest -m integration tests/integration/test_watchlist_repository_db.py
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.watchlist import repository
from market_data_svc.watchlist.logic import PriceWindow, advance, initial_state
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

pytestmark = pytest.mark.integration

_EXCHANGE = "itest"
_INTERVAL = "1m"
_BASE = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)

_INSERT_CANDLE_SQL = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count)
    VALUES
        (:exchange, :symbol, :interval, :open_time, :close_time,
         :open, :high, :low, :close, 1, 1, 1)
    ON CONFLICT ON CONSTRAINT uq_candle DO NOTHING
    """
)


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            candles = await conn.scalar(text("SELECT to_regclass('market_data.candles')"))
            watchlist = await conn.scalar(text("SELECT to_regclass('market_data.watchlist_entries')"))
    except Exception as exc:  # pragma: no cover - infra not running
        await engine.dispose()
        pytest.skip(f"database unavailable: {exc}")
    if candles is None or watchlist is None:
        await engine.dispose()
        pytest.skip("market_data tables missing — run migrations first (0038)")
    yield engine
    await engine.dispose()


@pytest.fixture()
def symbol() -> str:
    return f"WLTEST-{uuid.uuid4().hex[:8].upper()}"


@pytest.fixture()
def owner() -> str:
    return f"itest-{uuid.uuid4().hex[:8]}"


@pytest.fixture()
async def session_factory(
    engine: AsyncEngine, symbol: str, owner: str
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    async with factory() as session:
        await session.execute(
            text("DELETE FROM market_data.candles WHERE exchange = :ex AND symbol = :sym"),
            {"ex": _EXCHANGE, "sym": symbol},
        )
        await session.execute(
            text("DELETE FROM market_data.watchlist_entries WHERE owner = :owner"),
            {"owner": owner},
        )
        await session.commit()


async def _seed_candles(
    session: AsyncSession,
    symbol: str,
    bars: list[tuple[int, float, float, float, float]],  # (minute, open, high, low, close)
) -> None:
    for minute, open_p, high, low, close in bars:
        open_time = _BASE + timedelta(minutes=minute)
        await session.execute(
            _INSERT_CANDLE_SQL,
            {
                "exchange": _EXCHANGE,
                "symbol": symbol,
                "interval": _INTERVAL,
                "open_time": open_time,
                "close_time": open_time + timedelta(minutes=1),
                "open": open_p,
                "high": high,
                "low": low,
                "close": close,
            },
        )
    await session.commit()


@pytest.mark.asyncio
async def test_latest_candle_and_staleness_bound(
    session_factory: async_sessionmaker[AsyncSession], symbol: str
) -> None:
    async with session_factory() as session:
        await _seed_candles(session, symbol, [(0, 100, 101, 99, 100.5), (1, 100.5, 102, 100, 101.0)])

        latest = await repository.fetch_latest_candle(
            session, exchange=_EXCHANGE, symbol=symbol, interval=_INTERVAL, not_before=_BASE
        )
        assert latest is not None
        assert latest.close == 101.0
        assert latest.open_time == _BASE + timedelta(minutes=1)

        # A staleness bound after the newest candle finds nothing.
        stale = await repository.fetch_latest_candle(
            session,
            exchange=_EXCHANGE,
            symbol=symbol,
            interval=_INTERVAL,
            not_before=_BASE + timedelta(hours=1),
        )
        assert stale is None


@pytest.mark.asyncio
async def test_price_window_aggregates_only_past_cursor(
    session_factory: async_sessionmaker[AsyncSession], symbol: str
) -> None:
    async with session_factory() as session:
        await _seed_candles(
            session,
            symbol,
            [
                (0, 100, 100, 100, 100),  # entry candle — before/at cursor
                (1, 100, 110, 99, 105),
                (2, 105, 107, 92, 96),
            ],
        )
        cursor = _BASE  # entry candle's open_time

        window = await repository.fetch_price_window(
            session, exchange=_EXCHANGE, symbol=symbol, interval=_INTERVAL, after_open_time=cursor
        )

        assert window is not None
        assert window.high == 110.0
        assert window.low == 92.0
        assert window.last_close == 96.0
        assert window.last_open_time == _BASE + timedelta(minutes=2)

        # Nothing beyond the tail → no window.
        empty = await repository.fetch_price_window(
            session, exchange=_EXCHANGE, symbol=symbol, interval=_INTERVAL, after_open_time=window.last_open_time
        )
        assert empty is None


@pytest.mark.asyncio
async def test_insert_conflict_returns_none_and_tracking_update_keeps_entry_price(
    session_factory: async_sessionmaker[AsyncSession], symbol: str, owner: str
) -> None:
    state = initial_state(entry_price=100.0, entry_time=_BASE + timedelta(minutes=1), entry_candle_open_time=_BASE)
    async with session_factory() as session:
        record = await repository.insert_entry(
            session,
            owner=owner,
            symbol=symbol,
            exchange=_EXCHANGE,
            added_at=_BASE,
            entry_price_source="candle_1m",
            state=state,
            now=_BASE,
        )
        assert record is not None

        duplicate = await repository.insert_entry(
            session,
            owner=owner,
            symbol=symbol,
            exchange=_EXCHANGE,
            added_at=_BASE + timedelta(minutes=5),
            entry_price_source="candle_1m",
            state=initial_state(
                entry_price=999.0,
                entry_time=_BASE + timedelta(minutes=5),
                entry_candle_open_time=_BASE + timedelta(minutes=4),
            ),
            now=_BASE + timedelta(minutes=5),
        )
        assert duplicate is None

        # Advance through two windows applied OUT of order — extremes must
        # converge (GREATEST/LEAST) and entry_price must never move.
        later = advance(
            state,
            PriceWindow(
                high=120.0,
                low=95.0,
                last_close=118.0,
                last_open_time=_BASE + timedelta(minutes=10),
                last_close_time=_BASE + timedelta(minutes=11),
            ),
        )
        earlier = advance(
            state,
            PriceWindow(
                high=104.0,
                low=90.0,
                last_close=101.0,
                last_open_time=_BASE + timedelta(minutes=5),
                last_close_time=_BASE + timedelta(minutes=6),
            ),
        )
        await repository.update_tracking(session, entry_id=record.entry_id, state=later, now=_BASE)
        await repository.update_tracking(session, entry_id=record.entry_id, state=earlier, now=_BASE)
        await session.commit()

    async with session_factory() as session:
        stored = await repository.get_entry(session, entry_id=record.entry_id)
        assert stored is not None
        assert stored.entry_price == 100.0  # immutable
        assert stored.state.highest_price == 120.0
        assert stored.state.lowest_price == 90.0
        # The stale write must not drag last_price backwards.
        assert stored.state.last_price == 118.0
        assert stored.state.max_gain_pct == pytest.approx(20.0)
        assert stored.state.max_drawdown_pct == pytest.approx(-10.0)


@pytest.mark.asyncio
async def test_list_count_delete_roundtrip(
    session_factory: async_sessionmaker[AsyncSession], symbol: str, owner: str
) -> None:
    state = initial_state(entry_price=50.0, entry_time=_BASE, entry_candle_open_time=_BASE)
    async with session_factory() as session:
        record = await repository.insert_entry(
            session,
            owner=owner,
            symbol=symbol,
            exchange=_EXCHANGE,
            added_at=_BASE,
            entry_price_source="candle_1m",
            state=state,
            now=_BASE,
        )
        assert record is not None
        await session.commit()

    async with session_factory() as session:
        listed = await repository.list_entries(session, owner=owner)
        assert [r.entry_id for r in listed] == [record.entry_id]
        assert await repository.count_entries(session, owner=owner) == 1

        assert await repository.delete_entry(session, entry_id=record.entry_id) is True
        assert await repository.delete_entry(session, entry_id=record.entry_id) is False
        await session.commit()
