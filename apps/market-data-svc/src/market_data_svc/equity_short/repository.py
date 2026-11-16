"""All SQL for the two FINRA short-side feeds. Parsers and logic stay pure.

Both writers are upserts keyed on the natural key rather than inserts: FINRA
revises past settlements (there is a ``revisionFlag`` on the feed) and re-serves
corrected Reg SHO files, so a re-pull of an already-stored day must overwrite it
instead of colliding or silently doing nothing. A stale row that survives a
correction is exactly the kind of quiet wrongness this platform has been bitten
by before.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.equity_short.finra import ShortInterestRow, ShortVolumeRow

_UPSERT_SHORT_INTEREST = text(
    """
    INSERT INTO market_data.equity_short_interest
        (symbol, settlement_date, market_class, issue_name, short_qty,
         previous_short_qty, avg_daily_volume, days_to_cover, change_pct, ingested_at)
    VALUES
        (:symbol, :settlement_date, :market_class, :issue_name, :short_qty,
         :previous_short_qty, :avg_daily_volume, :days_to_cover, :change_pct, :ingested_at)
    ON CONFLICT (symbol, settlement_date) DO UPDATE SET
        market_class = EXCLUDED.market_class,
        issue_name = EXCLUDED.issue_name,
        short_qty = EXCLUDED.short_qty,
        previous_short_qty = EXCLUDED.previous_short_qty,
        avg_daily_volume = EXCLUDED.avg_daily_volume,
        days_to_cover = EXCLUDED.days_to_cover,
        change_pct = EXCLUDED.change_pct,
        ingested_at = EXCLUDED.ingested_at
    """
)

_UPSERT_SHORT_VOLUME = text(
    """
    INSERT INTO market_data.equity_short_volume
        (symbol, trade_date, short_volume, short_exempt_volume, total_volume, ingested_at)
    VALUES
        (:symbol, :trade_date, :short_volume, :short_exempt_volume, :total_volume, :ingested_at)
    ON CONFLICT (symbol, trade_date) DO UPDATE SET
        short_volume = EXCLUDED.short_volume,
        short_exempt_volume = EXCLUDED.short_exempt_volume,
        total_volume = EXCLUDED.total_volume,
        ingested_at = EXCLUDED.ingested_at
    """
)

_LATEST_SETTLEMENT = text("SELECT max(settlement_date) FROM market_data.equity_short_interest")

_STORED_VOLUME_DATES = text(
    """
    SELECT DISTINCT trade_date
    FROM market_data.equity_short_volume
    WHERE trade_date >= :since
    """
)

_PRUNE_VOLUME = text("DELETE FROM market_data.equity_short_volume WHERE trade_date < :before")

#: The universe: the newest settlement, ordered by how many days of average
#: volume it would take to buy the position back. Listed venues only.
_UNIVERSE = text(
    """
    SELECT symbol, days_to_cover, short_qty, avg_daily_volume
    FROM market_data.equity_short_interest
    WHERE settlement_date = :settlement_date
      AND market_class = ANY(:market_classes)
      AND days_to_cover >= :min_days_to_cover
      AND avg_daily_volume >= :min_avg_daily_volume
    ORDER BY days_to_cover DESC
    LIMIT :limit
    """
)

_SHORT_INTEREST_FOR_SYMBOL = text(
    """
    SELECT symbol, settlement_date, short_qty, previous_short_qty,
           avg_daily_volume, days_to_cover, change_pct
    FROM market_data.equity_short_interest
    WHERE symbol = :symbol
    ORDER BY settlement_date DESC
    LIMIT 2
    """
)

_SHORT_VOLUME_FOR_SYMBOL = text(
    """
    SELECT trade_date, short_volume, short_exempt_volume, total_volume
    FROM market_data.equity_short_volume
    WHERE symbol = :symbol
      AND trade_date >= :since
    ORDER BY trade_date
    """
)


async def upsert_short_interest(executor: AsyncExecutor, rows: list[ShortInterestRow], *, now: datetime) -> int:
    if not rows:
        return 0
    payload = [
        {
            "symbol": r.symbol,
            "settlement_date": r.settlement_date,
            "market_class": r.market_class,
            "issue_name": r.issue_name,
            "short_qty": r.short_qty,
            "previous_short_qty": r.previous_short_qty,
            "avg_daily_volume": r.avg_daily_volume,
            "days_to_cover": r.days_to_cover,
            "change_pct": r.change_pct,
            "ingested_at": now,
        }
        for r in rows
    ]
    # No explicit commit: ``get_session()`` commits on clean exit, and the
    # executor protocol this module is typed against is deliberately just
    # ``execute`` so tests can stub it without a session.
    await executor.execute(_UPSERT_SHORT_INTEREST, payload)
    return len(payload)


async def upsert_short_volume(executor: AsyncExecutor, rows: list[ShortVolumeRow], *, now: datetime) -> int:
    if not rows:
        return 0
    payload = [
        {
            "symbol": r.symbol,
            "trade_date": r.trade_date,
            "short_volume": r.short_volume,
            "short_exempt_volume": r.short_exempt_volume,
            "total_volume": r.total_volume,
            "ingested_at": now,
        }
        for r in rows
    ]
    await executor.execute(_UPSERT_SHORT_VOLUME, payload)
    return len(payload)


async def latest_settlement_date(executor: AsyncExecutor) -> date | None:
    result = await executor.execute(_LATEST_SETTLEMENT)
    value = result.scalar()
    return value if isinstance(value, date) else None


async def stored_volume_dates(executor: AsyncExecutor, *, since: date) -> set[date]:
    result = await executor.execute(_STORED_VOLUME_DATES, {"since": since})
    return {row[0] for row in result.fetchall()}


async def prune_short_volume(executor: AsyncExecutor, *, before: date) -> None:
    await executor.execute(_PRUNE_VOLUME, {"before": before})


async def fetch_universe(
    executor: AsyncExecutor,
    *,
    settlement_date: date,
    market_classes: list[str],
    min_days_to_cover: float,
    min_avg_daily_volume: int,
    limit: int,
) -> list[dict[str, Any]]:
    result = await executor.execute(
        _UNIVERSE,
        {
            "settlement_date": settlement_date,
            "market_classes": market_classes,
            "min_days_to_cover": min_days_to_cover,
            "min_avg_daily_volume": min_avg_daily_volume,
            "limit": limit,
        },
    )
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_short_interest_history(executor: AsyncExecutor, *, symbol: str) -> list[dict[str, Any]]:
    """The two newest settlements for one symbol — current, and what to compare it to."""
    result = await executor.execute(_SHORT_INTEREST_FOR_SYMBOL, {"symbol": symbol})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_short_volume_window(executor: AsyncExecutor, *, symbol: str, since: date) -> list[dict[str, Any]]:
    result = await executor.execute(_SHORT_VOLUME_FOR_SYMBOL, {"symbol": symbol, "since": since})
    return [dict(row._mapping) for row in result.fetchall()]
