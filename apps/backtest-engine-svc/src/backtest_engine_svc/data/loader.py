"""Fetch OHLCV candles + funding events from market_data.* for backtest input.

Canonical DB→engine loader (lifted from learning-agent so there is one copy).
The autonomous loop and the operator backtest worker both use this, preserving
the load-bearing contract: candles are deduped one-per-time-bucket and the
``exchange`` filter is REQUIRED (the table holds the same (symbol, interval)
under binance perp / binance_spot / mock, and mixing them corrupts the series).
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from platform_models import EQUITY_EXCHANGES, get_calendar

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession


_INTERVAL_TO_TRUNC: dict[str, str] = {
    "1m": "minute",
    "5m": "minute",
    "15m": "minute",
    "1h": "hour",
    "4h": "hour",
    "1d": "day",
}

_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

#: Finer stored interval each coarser one can be aggregated from when native
#: rows underfill the window. Live ingestion stores 1m/5m/1h; 15m has NO
#: native rows at all, 5m history only starts 2026-01-30, and native 4h/1d
#: are stale one-shot backfills — while 1m/1h run deep. Mirrors the chart
#: API's aggregation sources (candle_query.SUPPORTED_INTERVALS).
_AGGREGATE_SOURCES: dict[str, str] = {
    "5m": "1m",
    "15m": "1m",
    "4h": "1h",
    "1d": "1h",
}

#: Fall back to aggregation when native rows cover less than this share of
#: the requested window.
_NATIVE_COVERAGE_MIN = 0.9

#: Exchanges whose bars follow NYSE sessions: the live equity venue plus the
#: adjusted research store (E3.4). Aggregation fallback is DISABLED for them —
#: native 1d rows exist only for trading days (~69% of calendar days), so the
#: calendar-day expected-bar count would misread healthy coverage as a gap and
#: silently splice UTC-day aggregates of RTH-only 1h bars over the official
#: dailies. Their daily bars are native or nothing.
_SESSION_GAPPED_EXCHANGES: frozenset[str] = frozenset(EQUITY_EXCHANGES) | {"alpaca_adj"}


# market-data-svc currently polls Binance every ~2s and inserts each
# response into ``market_data.candles`` with the configured interval
# label, so a row count of "15k '1h' candles in 70 hours" reflects
# poll cadence, not actual hourly closes. We dedupe with DISTINCT ON
# the truncated time-bucket and keep the latest snapshot per bucket
# (most recent close_time wins) so the backtest sees one OHLCV bar
# per period.
#
# The ``exchange`` filter is REQUIRED: the same (symbol, interval) lives
# under multiple exchanges (binance perp + binance_spot + mock). Without
# it the DISTINCT-ON dedup picks an arbitrary exchange per time-bucket,
# splicing perp and spot prices hour-to-hour into a corrupted series
# (2026-06-13 finding: BTC backtest trade count 5 → 44 under pollution).
_CANDLES_SQL = text(
    """
    SELECT DISTINCT ON (date_trunc(:trunc_unit, close_time))
           close_time, open, high, low, close, volume
    FROM market_data.candles
    WHERE symbol = :symbol
      AND interval = :interval
      AND exchange = :exchange
      AND close_time >= :period_start
      AND close_time <= :period_end
    ORDER BY date_trunc(:trunc_unit, close_time), close_time DESC
    """
)


async def fetch_candles(
    db: AsyncSession,
    *,
    symbol: str,
    interval: str,
    lookback_days: int,
    now: datetime,
    exchange: str = "binance",
) -> list[dict[str, Any]]:
    """Return OHLCV dicts shaped for `BacktestRequest.candles`.

    Output keys: ``timestamp`` (ISO 8601 string), ``open``, ``high``,
    ``low``, ``close``, ``volume`` (all floats).

    ``exchange`` pins the venue (default ``"binance"`` = the perp market all
    strategies trade). It MUST be set — the table holds the same (symbol,
    interval) under binance / binance_spot / mock, and mixing them corrupts
    the series.
    """
    period_start = now - timedelta(days=lookback_days)
    trunc_unit = _INTERVAL_TO_TRUNC.get(interval, "hour")
    rows = await db.execute(
        _CANDLES_SQL,
        {
            "symbol": symbol,
            "interval": interval,
            "exchange": exchange,
            "period_start": period_start,
            "period_end": now,
            "trunc_unit": trunc_unit,
        },
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "timestamp": r.close_time.isoformat(),
                "open": float(r.open),
                "high": float(r.high),
                "low": float(r.low),
                "close": float(r.close),
                "volume": float(r.volume),
            }
        )
    out.sort(key=lambda c: c["timestamp"])
    return out


async def fetch_candles_range(
    db: AsyncSession,
    *,
    symbol: str,
    interval: str,
    start: datetime,
    end: datetime,
    exchange: str = "binance",
) -> list[dict[str, Any]]:
    """Explicit-range variant of :func:`fetch_candles` for operator backtests.

    Same dedup + exchange-filter contract; the operator picks an absolute
    [start, end] window instead of a lookback-from-now.
    """
    trunc_unit = _INTERVAL_TO_TRUNC.get(interval, "hour")
    rows = await db.execute(
        _CANDLES_SQL,
        {
            "symbol": symbol,
            "interval": interval,
            "exchange": exchange,
            "period_start": start,
            "period_end": end,
            "trunc_unit": trunc_unit,
        },
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "timestamp": r.close_time.isoformat(),
                "open": float(r.open),
                "high": float(r.high),
                "low": float(r.low),
                "close": float(r.close),
                "volume": float(r.volume),
            }
        )
    out.sort(key=lambda c: c["timestamp"])
    return out


# Aggregate a coarse bar from deduped fine bars. The inner dedup applies the
# same one-snapshot-per-bucket + exchange contract as _CANDLES_SQL; the outer
# time_bucket relies on the platform's close_time convention (xx:..:59.999,
# strictly inside its bar), so no boundary offset is needed. first()/last()
# are TimescaleDB aggregates (already used by the chart API).
_AGGREGATED_CANDLES_SQL = text(
    """
    WITH deduped AS (
        SELECT DISTINCT ON (date_trunc(:trunc_unit, close_time))
               close_time, open, high, low, close, volume
        FROM market_data.candles
        WHERE symbol = :symbol
          AND interval = :interval
          AND exchange = :exchange
          AND close_time >= :period_start
          AND close_time <= :period_end
        ORDER BY date_trunc(:trunc_unit, close_time), close_time DESC
    )
    SELECT time_bucket(:bucket_width, close_time) AS bucket_start,
           first(open, close_time) AS open,
           max(high) AS high,
           min(low) AS low,
           last(close, close_time) AS close,
           sum(volume) AS volume,
           max(close_time) AS close_time
    FROM deduped
    GROUP BY bucket_start
    ORDER BY bucket_start
    """
)


async def fetch_candles_range_with_fallback(
    db: AsyncSession,
    *,
    symbol: str,
    interval: str,
    start: datetime,
    end: datetime,
    exchange: str = "binance",
) -> tuple[list[dict[str, Any]], str | None]:
    """Range fetch that aggregates from a finer stored interval when needed.

    Returns ``(candles, fallback_source)`` — ``fallback_source`` is the finer
    interval the bars were aggregated from, or ``None`` when native rows
    served the window. Fallback triggers when native rows cover less than
    ``_NATIVE_COVERAGE_MIN`` of the expected bar count AND the aggregate has
    more bars (15m has no native rows at all; 5m history starts 2026-01-30).
    """
    native = await fetch_candles_range(db, symbol=symbol, interval=interval, start=start, end=end, exchange=exchange)
    if exchange in _SESSION_GAPPED_EXCHANGES:
        return native, None
    source = _AGGREGATE_SOURCES.get(interval)
    seconds = _INTERVAL_SECONDS.get(interval)
    if source is None or not seconds:
        return native, None
    expected = int((end - start).total_seconds() // seconds)
    if expected <= 0 or len(native) >= _NATIVE_COVERAGE_MIN * expected:
        return native, None

    rows = await db.execute(
        _AGGREGATED_CANDLES_SQL,
        {
            "symbol": symbol,
            "interval": source,
            "exchange": exchange,
            "period_start": start,
            "period_end": end,
            "trunc_unit": _INTERVAL_TO_TRUNC[source],
            "bucket_width": timedelta(seconds=seconds),
        },
    )
    aggregated: list[dict[str, Any]] = []
    for r in rows:
        aggregated.append(
            {
                "timestamp": r.close_time.isoformat(),
                "open": float(r.open),
                "high": float(r.high),
                "low": float(r.low),
                "close": float(r.close),
                "volume": float(r.volume),
            }
        )
    aggregated.sort(key=lambda c: c["timestamp"])
    if len(aggregated) > len(native):
        return aggregated, source
    return native, None


_FUNDING_RATES_SQL = text(
    """
    SELECT funding_time, funding_rate, mark_price
    FROM market_data.funding_rates
    WHERE symbol = :symbol
      AND funding_time >= :period_start
      AND funding_time <= :period_end
    ORDER BY funding_time ASC
    """
)


async def fetch_funding_rates(
    db: AsyncSession,
    *,
    symbol: str,
    lookback_days: int,
    now: datetime,
) -> list[dict[str, Any]]:
    """Return funding-rate events shaped for ``BacktestRequest.funding_rates``.

    Output keys per dict:

    * ``funding_time`` — ISO 8601 string (UTC).
    * ``funding_rate`` — float, the rate paid for the 8h period
      beginning at ``funding_time``.
    * ``mark_price`` — float or ``None`` (Binance backfill leaves
      ``index_price`` and sometimes ``mark_price`` NULL).
    """
    period_start = now - timedelta(days=lookback_days)
    return await _run_funding_query(db, symbol=symbol, period_start=period_start, period_end=now)


async def fetch_funding_rates_range(
    db: AsyncSession,
    *,
    symbol: str,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    """Explicit-range funding fetch for operator backtests."""
    return await _run_funding_query(db, symbol=symbol, period_start=start, period_end=end)


async def _run_funding_query(
    db: AsyncSession,
    *,
    symbol: str,
    period_start: datetime,
    period_end: datetime,
) -> list[dict[str, Any]]:
    rows = await db.execute(
        _FUNDING_RATES_SQL,
        {"symbol": symbol, "period_start": period_start, "period_end": period_end},
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "funding_time": r.funding_time.isoformat(),
                "funding_rate": float(r.funding_rate),
                "mark_price": float(r.mark_price) if r.mark_price is not None else None,
            }
        )
    out.sort(key=lambda e: e["funding_time"])
    return out


def session_lookback_start(exchange: str, *, sessions: int, now: datetime) -> datetime:
    """Start instant that spans the last ``sessions`` TRADING days (E3.6).

    Daily-bar warmups are counted in bars, not wall-clock days: 30 daily
    equity bars span ~42 calendar days (weekends + holidays). For 24/7
    venues this degrades to ``now - sessions days`` exactly.
    """
    if exchange not in _SESSION_GAPPED_EXCHANGES:
        return now - timedelta(days=sessions)
    calendar = get_calendar("alpaca")  # alpaca_adj shares the NYSE calendar
    remaining = sessions
    cursor = now.date()
    # Bounded walk: sessions ≈ 5/7 of days; 2x + slack covers holiday runs.
    for _ in range(sessions * 3 + 30):
        if remaining <= 0:
            break
        cursor -= timedelta(days=1)
        if calendar.is_trading_day(cursor):
            remaining -= 1
    session = calendar.session_on(cursor)
    if session is not None:
        return session.open_at
    # cursor landed on a non-trading day only if the walk exhausted its
    # bound without finding enough sessions — fall back conservatively.
    return now - timedelta(days=sessions * 2)
