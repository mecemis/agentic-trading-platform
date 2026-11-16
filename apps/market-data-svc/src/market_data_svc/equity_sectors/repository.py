"""All SQL for the equity sector lane. Metrics stay pure.

Writes are upserts on the natural key: the universe is re-fetched daily and a
company's sector, cap and price all move, so a re-run must overwrite rather than
collide. Adjusted bars are re-fetched whenever a split changes history — the
whole point of the adjusted series is that yesterday's numbers change when a
corporate action lands, so ON CONFLICT DO NOTHING would freeze exactly the rows
that needed updating.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.equity_sectors.nasdaq import UniverseRow

_UPSERT_UNIVERSE = text(
    """
    INSERT INTO market_data.equity_universe
        (symbol, name, sector, industry, country, market_cap, last_sale, day_volume,
         ipo_year, is_etf, updated_at)
    VALUES
        (:symbol, :name, :sector, :industry, :country, :market_cap, :last_sale, :day_volume,
         :ipo_year, :is_etf, :updated_at)
    ON CONFLICT (symbol) DO UPDATE SET
        name = EXCLUDED.name,
        sector = EXCLUDED.sector,
        industry = EXCLUDED.industry,
        country = EXCLUDED.country,
        market_cap = EXCLUDED.market_cap,
        last_sale = EXCLUDED.last_sale,
        day_volume = EXCLUDED.day_volume,
        ipo_year = EXCLUDED.ipo_year,
        is_etf = EXCLUDED.is_etf,
        updated_at = EXCLUDED.updated_at
    """
)

_UPSERT_BARS = text(
    """
    INSERT INTO market_data.equity_daily_adjusted
        (symbol, adjustment, trade_date, open, high, low, close, volume, ingested_at)
    VALUES
        (:symbol, :adjustment, :trade_date, :open, :high, :low, :close, :volume, :ingested_at)
    ON CONFLICT (symbol, adjustment, trade_date) DO UPDATE SET
        open = EXCLUDED.open,
        high = EXCLUDED.high,
        low = EXCLUDED.low,
        close = EXCLUDED.close,
        volume = EXCLUDED.volume,
        ingested_at = EXCLUDED.ingested_at
    """
)

_LATEST_BAR_DATES = text(
    """
    SELECT symbol, min(newest) AS newest
    FROM (
        SELECT symbol, adjustment, max(trade_date) AS newest
        FROM market_data.equity_daily_adjusted
        GROUP BY symbol, adjustment
    ) per_basis
    GROUP BY symbol
    """
)

_UNIVERSE = text(
    """
    SELECT symbol, name, sector, industry, country, market_cap, last_sale, day_volume, is_etf
    FROM market_data.equity_universe
    -- CAST rather than a bare bind: asyncpg cannot infer the type of an
    -- untyped NULL parameter and refuses the statement outright. The `::type`
    -- shorthand is not an option either — SQLAlchemy reads it as part of the
    -- parameter name.
    WHERE (CAST(:sector AS VARCHAR) IS NULL OR sector = CAST(:sector AS VARCHAR))
      AND (CAST(:include_etfs AS BOOLEAN) OR NOT is_etf)
    ORDER BY market_cap DESC NULLS LAST
    """
)

_BARS_FOR_SYMBOLS = text(
    """
    SELECT symbol, trade_date, close, volume
    FROM market_data.equity_daily_adjusted
    WHERE symbol = ANY(:symbols)
      AND adjustment = :adjustment
      AND trade_date >= :since
    ORDER BY symbol, trade_date
    """
)

#: Full OHLCV for ONE symbol on one basis — what the squeeze read needs, since
#: it measures highs, lows and true range rather than closes alone.
_OHLCV_FOR_SYMBOL = text(
    """
    SELECT trade_date, open, high, low, close, volume
    FROM market_data.equity_daily_adjusted
    WHERE symbol = :symbol
      AND adjustment = :adjustment
      AND trade_date >= :since
    ORDER BY trade_date
    """
)

_COVERAGE = text(
    """
    SELECT count(DISTINCT symbol) AS symbols, max(trade_date) AS newest, count(*) AS bars
    FROM market_data.equity_daily_adjusted
    WHERE adjustment = :adjustment
    """
)


async def upsert_universe(executor: AsyncExecutor, rows: list[UniverseRow], *, now: datetime) -> int:
    """Store the investable set. ETFs arrive through :func:`upsert_etf_rows`."""
    if not rows:
        return 0
    payload = [
        {
            "symbol": r.symbol,
            "name": r.name,
            "sector": r.sector_key,
            "industry": r.industry,
            "country": r.country,
            "market_cap": r.market_cap,
            "last_sale": r.last_sale,
            "day_volume": r.day_volume,
            "ipo_year": r.ipo_year,
            "is_etf": False,
            "updated_at": now,
        }
        for r in rows
    ]
    await executor.execute(_UPSERT_UNIVERSE, payload)
    return len(payload)


async def upsert_etf_rows(executor: AsyncExecutor, symbols: list[str], *, now: datetime) -> int:
    """Register the tracked ETFs so one hydration path covers them too."""
    if not symbols:
        return 0
    payload = [
        {
            "symbol": s,
            "name": None,
            "sector": None,
            "industry": None,
            "country": None,
            "market_cap": None,
            "last_sale": None,
            "day_volume": None,
            "ipo_year": None,
            "is_etf": True,
            "updated_at": now,
        }
        for s in symbols
    ]
    await executor.execute(_UPSERT_UNIVERSE, payload)
    return len(payload)


async def upsert_bars(executor: AsyncExecutor, rows: list[dict[str, Any]], *, adjustment: str, now: datetime) -> int:
    """Store bars under one basis. ``adjustment`` is part of the key, not a tag:
    the same symbol and session has a different close under each."""
    if not rows:
        return 0
    payload = [{**row, "adjustment": adjustment, "ingested_at": now} for row in rows]
    await executor.execute(_UPSERT_BARS, payload)
    return len(payload)


async def latest_bar_dates(executor: AsyncExecutor) -> dict[str, date]:
    """Newest session per symbol, taken as the OLDEST across bases.

    The cursor drives an incremental fetch for both bases at once, so it has to
    be the one that leaves neither behind: if `split` is a day stale and `all` is
    current, resuming from `all` would strand `split` forever.
    """
    result = await executor.execute(_LATEST_BAR_DATES)
    return {row[0]: row[1] for row in result.fetchall()}


async def fetch_universe(
    executor: AsyncExecutor, *, sector: str | None = None, include_etfs: bool = False
) -> list[dict[str, Any]]:
    result = await executor.execute(_UNIVERSE, {"sector": sector, "include_etfs": include_etfs})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_bars(
    executor: AsyncExecutor, *, symbols: list[str], since: date, adjustment: str = "all"
) -> list[dict[str, Any]]:
    if not symbols:
        return []
    result = await executor.execute(_BARS_FOR_SYMBOLS, {"symbols": symbols, "since": since, "adjustment": adjustment})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_ohlcv(executor: AsyncExecutor, *, symbol: str, since: date, adjustment: str) -> list[dict[str, Any]]:
    """One symbol's full daily bars on one basis, oldest first."""
    result = await executor.execute(_OHLCV_FOR_SYMBOL, {"symbol": symbol, "since": since, "adjustment": adjustment})
    return [dict(row._mapping) for row in result.fetchall()]


async def coverage(executor: AsyncExecutor, *, adjustment: str = "all") -> dict[str, Any]:
    """Symbols, newest session and row count — the freshness the API reports."""
    result = await executor.execute(_COVERAGE, {"adjustment": adjustment})
    row = result.fetchone()
    return dict(row._mapping) if row is not None else {"symbols": 0, "newest": None, "bars": 0}


_LATEST_SHORT_INTEREST = text(
    """
    SELECT DISTINCT ON (symbol) symbol, days_to_cover, change_pct, settlement_date
    FROM market_data.equity_short_interest
    WHERE symbol = ANY(:symbols)
    ORDER BY symbol, settlement_date DESC
    """
)

_WRITE_SNAPSHOT = text(
    """
    INSERT INTO market_data.equity_sector_snapshots (view_key, generated_at, payload)
    VALUES (:view_key, :generated_at, CAST(:payload AS jsonb))
    ON CONFLICT (view_key, generated_at) DO UPDATE SET payload = EXCLUDED.payload
    """
)

_LATEST_SNAPSHOT = text(
    """
    SELECT payload, generated_at
    FROM market_data.equity_sector_snapshots
    WHERE view_key = :view_key
    ORDER BY generated_at DESC
    LIMIT 1
    """
)

_PRUNE_SNAPSHOTS = text("DELETE FROM market_data.equity_sector_snapshots WHERE generated_at < :before")


async def fetch_short_interest(executor: AsyncExecutor, *, symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Newest settlement per symbol, keyed by symbol. Empty when none stored."""
    if not symbols:
        return {}
    result = await executor.execute(_LATEST_SHORT_INTEREST, {"symbols": symbols})
    return {row[0]: dict(row._mapping) for row in result.fetchall()}


async def write_snapshot(executor: AsyncExecutor, *, view_key: str, generated_at: datetime, payload: str) -> None:
    await executor.execute(_WRITE_SNAPSHOT, {"view_key": view_key, "generated_at": generated_at, "payload": payload})


async def read_snapshot(executor: AsyncExecutor, *, view_key: str) -> tuple[Any, datetime] | None:
    result = await executor.execute(_LATEST_SNAPSHOT, {"view_key": view_key})
    row = result.fetchone()
    return (row[0], row[1]) if row is not None else None


async def prune_snapshots(executor: AsyncExecutor, *, before: datetime) -> None:
    await executor.execute(_PRUNE_SNAPSHOTS, {"before": before})


#: When a job last rewrote its whole series. Persisted rather than held in
#: memory: restarts are frequent (every merge deploys the stack), and a marker
#: that resets on restart turns a weekly 4.36M-row rewrite into a per-deploy one.
_READ_FULL_REFRESH = text(
    """
    SELECT last_full_refresh_at
    FROM market_data.hydrator_state
    WHERE job = :job
    """
)

_WRITE_FULL_REFRESH = text(
    """
    INSERT INTO market_data.hydrator_state (job, last_full_refresh_at, updated_at)
    VALUES (:job, :at, :at)
    ON CONFLICT (job) DO UPDATE SET
        last_full_refresh_at = EXCLUDED.last_full_refresh_at,
        updated_at = EXCLUDED.updated_at
    """
)


async def last_full_refresh_at(executor: AsyncExecutor, *, job: str) -> datetime | None:
    """When ``job`` last rewrote its whole series, or None if it never has."""
    result = await executor.execute(_READ_FULL_REFRESH, {"job": job})
    row = result.first()
    return None if row is None else row[0]


async def record_full_refresh(executor: AsyncExecutor, *, job: str, at: datetime) -> None:
    await executor.execute(_WRITE_FULL_REFRESH, {"job": job, "at": at})
