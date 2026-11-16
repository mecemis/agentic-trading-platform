"""SQL access for watchlist entries and their candle-derived prices.

Price reads reuse the stored ``market_data.candles`` hypertable — the same
live-ingested series the charts serve — so the watchlist adds zero exchange
traffic. All windows are bounded on ``open_time`` (the indexed column) to
keep chunk exclusion effective.

Tracking is pinned to a single fine interval (default 1m) so extremes are
exact "since added": mixing intervals would smear pre-add price action from
coarse candles into the window.

The UPDATE folds concurrent refreshes safely: extremes advance with
GREATEST/LEAST and the observation only moves forward in time, so two
overlapping refreshes converge on the same state.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.watchlist.logic import PriceWindow, TrackingState


@dataclass(frozen=True)
class LatestCandle:
    """Freshest stored candle for a pair — the entry-price source."""

    close: float
    open_time: datetime
    close_time: datetime


@dataclass(frozen=True)
class WatchlistRecord:
    """One persisted watchlist entry (transport form, floats)."""

    entry_id: str
    owner: str
    symbol: str
    exchange: str
    added_at: datetime
    entry_price: float
    entry_price_source: str
    state: TrackingState
    created_at: datetime
    updated_at: datetime
    note: str | None = None


_LATEST_CANDLE_SQL = """
SELECT close, open_time, close_time
FROM market_data.candles
WHERE exchange = :exchange
  AND symbol = :symbol
  AND interval = :interval
  AND open_time >= :not_before
ORDER BY open_time DESC
LIMIT 1
"""


async def fetch_latest_candle(
    executor: AsyncExecutor,
    *,
    exchange: str,
    symbol: str,
    interval: str,
    not_before: datetime,
) -> LatestCandle | None:
    """Freshest candle close for (exchange, symbol) — None if none recent enough."""
    result = await executor.execute(
        text(_LATEST_CANDLE_SQL),
        {"exchange": exchange, "symbol": symbol, "interval": interval, "not_before": not_before},
    )
    row = result.first()
    if row is None:
        return None
    return LatestCandle(close=float(row[0]), open_time=row[1], close_time=row[2])


# last() is a TimescaleDB aggregate (already used by the chart aggregates).
_PRICE_WINDOW_SQL = """
SELECT max(high), min(low), last(close, open_time), max(open_time), max(close_time)
FROM market_data.candles
WHERE exchange = :exchange
  AND symbol = :symbol
  AND interval = :interval
  AND open_time > :after
"""


async def fetch_price_window(
    executor: AsyncExecutor,
    *,
    exchange: str,
    symbol: str,
    interval: str,
    after_open_time: datetime,
) -> PriceWindow | None:
    """Aggregate all candles strictly after the entry's cursor — None if no new candles."""
    result = await executor.execute(
        text(_PRICE_WINDOW_SQL),
        {"exchange": exchange, "symbol": symbol, "interval": interval, "after": after_open_time},
    )
    row = result.first()
    if row is None or row[0] is None:
        return None
    return PriceWindow(
        high=float(row[0]),
        low=float(row[1]),
        last_close=float(row[2]),
        last_open_time=row[3],
        last_close_time=row[4],
    )


_ENTRY_COLUMNS = """
entry_id, owner, symbol, exchange, added_at, entry_price, entry_price_source,
last_price, last_price_at, last_candle_open_time,
highest_price_since_added, lowest_price_since_added,
created_at, updated_at, note
"""


def _to_record(row: Any) -> WatchlistRecord:
    entry_price = float(row[5])
    return WatchlistRecord(
        entry_id=str(row[0]),
        owner=row[1],
        symbol=row[2],
        exchange=row[3],
        added_at=row[4],
        entry_price=entry_price,
        entry_price_source=row[6],
        state=TrackingState(
            entry_price=entry_price,
            last_price=float(row[7]),
            last_price_at=row[8],
            last_candle_open_time=row[9],
            highest_price=float(row[10]),
            lowest_price=float(row[11]),
        ),
        created_at=row[12],
        updated_at=row[13],
        note=row[14],
    )


_INSERT_SQL = f"""
INSERT INTO market_data.watchlist_entries (
    owner, symbol, exchange, added_at, entry_price, entry_price_source,
    last_price, last_price_at, last_candle_open_time,
    highest_price_since_added, lowest_price_since_added,
    current_change_pct, max_gain_pct, max_drawdown_pct,
    created_at, updated_at, note
) VALUES (
    :owner, :symbol, :exchange, :added_at, :entry_price, :entry_price_source,
    :last_price, :last_price_at, :last_candle_open_time,
    :highest, :lowest,
    0, 0, 0,
    :now, :now, :note
)
ON CONFLICT ON CONSTRAINT uq_watchlist_owner_pair DO NOTHING
RETURNING {_ENTRY_COLUMNS}
"""


async def insert_entry(
    executor: AsyncExecutor,
    *,
    owner: str,
    symbol: str,
    exchange: str,
    added_at: datetime,
    entry_price_source: str,
    state: TrackingState,
    now: datetime,
    note: str | None = None,
) -> WatchlistRecord | None:
    """Insert a new entry; None means the (owner, exchange, symbol) row already exists."""
    result = await executor.execute(
        text(_INSERT_SQL),
        {
            "owner": owner,
            "symbol": symbol,
            "exchange": exchange,
            "added_at": added_at,
            "entry_price": state.entry_price,
            "entry_price_source": entry_price_source,
            "last_price": state.last_price,
            "last_price_at": state.last_price_at,
            "last_candle_open_time": state.last_candle_open_time,
            "highest": state.highest_price,
            "lowest": state.lowest_price,
            "now": now,
            "note": note,
        },
    )
    row = result.first()
    return _to_record(row) if row is not None else None


_GET_BY_PAIR_SQL = f"""
SELECT {_ENTRY_COLUMNS}
FROM market_data.watchlist_entries
WHERE owner = :owner AND exchange = :exchange AND symbol = :symbol
"""


async def get_entry_by_pair(
    executor: AsyncExecutor, *, owner: str, exchange: str, symbol: str
) -> WatchlistRecord | None:
    result = await executor.execute(text(_GET_BY_PAIR_SQL), {"owner": owner, "exchange": exchange, "symbol": symbol})
    row = result.first()
    return _to_record(row) if row is not None else None


_GET_BY_ID_SQL = f"""
SELECT {_ENTRY_COLUMNS}
FROM market_data.watchlist_entries
WHERE entry_id = :entry_id
"""


async def get_entry(executor: AsyncExecutor, *, entry_id: str) -> WatchlistRecord | None:
    result = await executor.execute(text(_GET_BY_ID_SQL), {"entry_id": entry_id})
    row = result.first()
    return _to_record(row) if row is not None else None


_UPDATE_NOTE_SQL = f"""
UPDATE market_data.watchlist_entries
SET note = :note, updated_at = :now
WHERE entry_id = :entry_id
RETURNING {_ENTRY_COLUMNS}
"""


async def update_note(
    executor: AsyncExecutor, *, entry_id: str, note: str | None, now: datetime
) -> WatchlistRecord | None:
    """Set/clear an entry's free-text note. None means the entry does not exist."""
    result = await executor.execute(text(_UPDATE_NOTE_SQL), {"entry_id": entry_id, "note": note, "now": now})
    row = result.first()
    return _to_record(row) if row is not None else None


_LIST_SQL = f"""
SELECT {_ENTRY_COLUMNS}
FROM market_data.watchlist_entries
WHERE owner = :owner
ORDER BY added_at DESC
"""


async def list_entries(executor: AsyncExecutor, *, owner: str) -> list[WatchlistRecord]:
    result = await executor.execute(text(_LIST_SQL), {"owner": owner})
    return [_to_record(row) for row in result.all()]


_COUNT_SQL = "SELECT count(*) FROM market_data.watchlist_entries WHERE owner = :owner"


async def count_entries(executor: AsyncExecutor, *, owner: str) -> int:
    result = await executor.execute(text(_COUNT_SQL), {"owner": owner})
    return int(result.scalar_one())


# entry_price and added_at are deliberately absent: they are immutable.
# GREATEST/LEAST + the forward-only time guard make concurrent refreshes
# commutative — both writers converge on the same extremes.
_UPDATE_TRACKING_SQL = """
UPDATE market_data.watchlist_entries
SET last_price = CASE WHEN :last_price_at >= last_price_at THEN :last_price ELSE last_price END,
    last_price_at = GREATEST(last_price_at, :last_price_at),
    last_candle_open_time = GREATEST(last_candle_open_time, :last_candle_open_time),
    highest_price_since_added = GREATEST(highest_price_since_added, :highest),
    lowest_price_since_added = LEAST(lowest_price_since_added, :lowest),
    current_change_pct = CASE
        WHEN :last_price_at >= last_price_at THEN :current_change_pct ELSE current_change_pct END,
    max_gain_pct = GREATEST(max_gain_pct, :max_gain_pct),
    max_drawdown_pct = LEAST(max_drawdown_pct, :max_drawdown_pct),
    updated_at = :now
WHERE entry_id = :entry_id
"""


async def update_tracking(
    executor: AsyncExecutor,
    *,
    entry_id: str,
    state: TrackingState,
    now: datetime,
) -> None:
    """Persist an advanced tracking state (never touches entry_price/added_at)."""
    await executor.execute(
        text(_UPDATE_TRACKING_SQL),
        {
            "entry_id": entry_id,
            "last_price": state.last_price,
            "last_price_at": state.last_price_at,
            "last_candle_open_time": state.last_candle_open_time,
            "highest": state.highest_price,
            "lowest": state.lowest_price,
            "current_change_pct": state.current_change_pct,
            "max_gain_pct": state.max_gain_pct,
            "max_drawdown_pct": state.max_drawdown_pct,
            "now": now,
        },
    )


_DELETE_SQL = "DELETE FROM market_data.watchlist_entries WHERE entry_id = :entry_id RETURNING entry_id"


async def delete_entry(executor: AsyncExecutor, *, entry_id: str) -> bool:
    """Delete one entry; False if it did not exist."""
    result = await executor.execute(text(_DELETE_SQL), {"entry_id": entry_id})
    return result.first() is not None
