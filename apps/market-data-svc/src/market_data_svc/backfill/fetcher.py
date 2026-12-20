"""Binance klines → market_data.candles fetch/store core for backfill.

Lifted from ``scripts/backfill_candles.py`` (perp) + ``backfill_spot_candles.py``
(spot) so live ingestion, the CLI, and the operator backfill worker all share ONE
insert path and ONE open-candle-drop rule. Idempotent: the INSERT uses
``ON CONFLICT (exchange, symbol, interval, open_time) DO NOTHING`` on the
``uq_candle`` constraint, so re-fetching a covered bucket only skips.

Perp klines come from ``fapi.binance.com`` and store under exchange ``binance``;
spot from ``api.binance.com`` and store under ``binance_spot`` — matching the rest
of the platform so perp and spot never mix in one series.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import text

KLINES_LIMIT = 1000  # Binance per-call max.

#: Whole-milliseconds per Binance kline interval. The service worker only ever
#: writes the native stored intervals (1m/5m/1h — the rest are aggregated on the
#: fly by candle_query), but the operator CLI (``scripts/backfill_candles.py``)
#: reuses this table to backfill any interval directly, so the full set is here.
INTERVAL_MS: dict[str, int] = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "6h": 21_600_000,
    "8h": 28_800_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
    "3d": 259_200_000,
    "1w": 604_800_000,
}


@dataclass(frozen=True)
class BinanceEndpoint:
    """Where to fetch klines and which exchange label to store them under."""

    base_url: str
    klines_path: str
    exchange: str


#: market_type → endpoint. Perp = USDT-M futures; spot = spot market.
ENDPOINTS: dict[str, BinanceEndpoint] = {
    "perp": BinanceEndpoint("https://fapi.binance.com", "/fapi/v1/klines", "binance"),
    "spot": BinanceEndpoint("https://api.binance.com", "/api/v3/klines", "binance_spot"),
}


def endpoint_for(market_type: str) -> BinanceEndpoint:
    ep = ENDPOINTS.get(market_type)
    if ep is None:
        raise ValueError(f"unknown market_type {market_type!r}; supported: {', '.join(ENDPOINTS)}")
    return ep


def to_binance_symbol(symbol: str) -> str:
    """``BTC-USDT`` → ``BTCUSDT`` (Binance's flat request form)."""
    return symbol.replace("-", "")


_INSERT_SQL = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count, created_at)
    VALUES
        (:exchange, :symbol, :interval, :open_time, :close_time,
         :open, :high, :low, :close, :volume, :quote_volume, :trade_count, NOW())
    ON CONFLICT (exchange, symbol, interval, open_time) DO NOTHING
    """
)

# asyncpg reports rowcount = -1 for a multi-row ``INSERT ... ON CONFLICT DO
# NOTHING`` (it can't attribute affected rows), and raw-``text()`` executemany
# can't use RETURNING — so we count how many of the chunk's open_times already
# exist and derive ``inserted = attempted - existing`` for an accurate counter.
_COUNT_EXISTING_SQL = text(
    """
    SELECT count(*) FROM market_data.candles
    WHERE exchange = :exchange AND symbol = :symbol AND interval = :interval
      AND open_time = ANY(:times)
    """
)


def parse_kline(raw: list[Any], *, symbol: str, interval: str, exchange: str) -> dict[str, Any]:
    """Map one Binance klines row (positional array) to INSERT params.

    Row layout: ``[open_time_ms, open, high, low, close, volume, close_time_ms,
    quote_volume, trade_count, ...]``. Decimals are built from ``str(...)`` to
    preserve the exchange's exact precision (never float()).
    """
    return {
        "exchange": exchange,
        "symbol": symbol,
        "interval": interval,
        "open_time": datetime.fromtimestamp(raw[0] / 1000, tz=UTC),
        "close_time": datetime.fromtimestamp(raw[6] / 1000, tz=UTC),
        "open": Decimal(str(raw[1])),
        "high": Decimal(str(raw[2])),
        "low": Decimal(str(raw[3])),
        "close": Decimal(str(raw[4])),
        "volume": Decimal(str(raw[5])),
        "quote_volume": Decimal(str(raw[7])),
        "trade_count": int(raw[8]),
    }


@dataclass(frozen=True)
class ChunkOutcome:
    """Result of storing one klines chunk."""

    rows_seen: int
    candles_written_attempt: int  # closed candles passed to INSERT (post open-drop)
    inserted: int  # new rows (rowcount from ON CONFLICT DO NOTHING)
    dropped_open: int  # still-open candles skipped
    last_open_time_ms: int | None  # for cursor advance; None if chunk empty


def _drop_open(rows: list[list[Any]], *, now_ms: int) -> tuple[list[list[Any]], int]:
    """Split rows into (closed, dropped_open_count) by ``close_time <= now``.

    Mirrors the live adapter's invariant: never persist the still-open candle
    as finalized history.
    """
    closed = [r for r in rows if r[6] <= now_ms]
    return closed, len(rows) - len(closed)


async def fetch_chunk(
    client: httpx.AsyncClient,
    endpoint: BinanceEndpoint,
    *,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
) -> list[list[Any]]:
    """Fetch up to ``KLINES_LIMIT`` klines in ``[start_ms, end_ms]``.

    ``client`` must be created with ``base_url=endpoint.base_url``. Raises
    ``httpx.HTTPStatusError`` on non-2xx (caller handles 429/451/backoff).
    """
    params: dict[str, str | int] = {
        "symbol": to_binance_symbol(symbol),
        "interval": interval,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": KLINES_LIMIT,
    }
    resp = await client.get(endpoint.klines_path, params=params)
    resp.raise_for_status()
    return resp.json()  # type: ignore[no-any-return]


async def store_chunk(
    session: Any,
    rows: list[list[Any]],
    *,
    symbol: str,
    interval: str,
    exchange: str,
    now_ms: int,
) -> ChunkOutcome:
    """Drop the open candle, INSERT the closed ones idempotently, commit.

    Returns a :class:`ChunkOutcome`. ``inserted`` is the count of genuinely-new
    rows, derived as ``attempted - already-present`` (asyncpg can't report
    ON-CONFLICT rowcount) so the operator-facing counter is accurate.
    """
    if not rows:
        return ChunkOutcome(0, 0, 0, 0, None)

    last_open_ms = int(rows[-1][0])
    closed, dropped = _drop_open(rows, now_ms=now_ms)
    if not closed:
        return ChunkOutcome(len(rows), 0, 0, dropped, last_open_ms)

    payloads = [parse_kline(r, symbol=symbol, interval=interval, exchange=exchange) for r in closed]
    existing = (
        await session.execute(
            _COUNT_EXISTING_SQL,
            {
                "exchange": exchange,
                "symbol": symbol,
                "interval": interval,
                "times": [p["open_time"] for p in payloads],
            },
        )
    ).scalar() or 0
    await session.execute(_INSERT_SQL, payloads)
    await session.commit()
    inserted = len(payloads) - int(existing)
    return ChunkOutcome(
        rows_seen=len(rows),
        candles_written_attempt=len(payloads),
        inserted=inserted,
        dropped_open=dropped,
        last_open_time_ms=last_open_ms,
    )


def next_cursor_ms(last_open_time_ms: int, chunk_end_ms: int, interval: str) -> int:
    """Advance the cursor past the last kline so the next chunk doesn't refetch it."""
    return max(last_open_time_ms + INTERVAL_MS[interval], chunk_end_ms)
