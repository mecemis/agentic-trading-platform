"""Alpaca stocks bars → market_data.candles fetch/store for equity backfill.

The venue-aware sibling of ``fetcher.py`` (Binance klines). Equity venues can't
use the Binance path — their symbols aren't Binance-listed and their bars are
session-gapped RTH data from Alpaca's ``/v2/stocks/{symbol}/bars`` feed. This
module gives the operator backfill worker an equity path that:

* fetches one page of bars in ``[start, end]`` (cursor-advance model, like the
  Binance fetcher — the runner re-calls with an advanced start; no page-token
  juggling needed);
* reuses the LIVE adapter's ``_from_alpaca_bar`` mapping (session-aware
  ``close_time`` — the daily bar closes at the session close, early closes
  included) so backfilled bars are byte-identical to live-ingested ones;
* drops the still-forming bar (``close_time`` after ``now − SIP delay``) and
  inserts idempotently under ``exchange='alpaca'`` via the SAME insert SQL the
  Binance path uses (``ON CONFLICT DO NOTHING``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from market_data_svc.adapters.alpaca import (
    _TIMEFRAME_BY_INTERVAL,
    ALPACA_DATA_URL,
    _from_alpaca_bar,
    _rfc3339,
)
from market_data_svc.backfill.fetcher import (
    _COUNT_EXISTING_SQL,
    _INSERT_SQL,
    ChunkOutcome,
)
from platform_models import MarketCalendar

__all__ = ["ALPACA_DATA_URL", "fetch_chunk_alpaca", "store_chunk_alpaca"]

#: Alpaca's documented ceiling for /v2/stocks/{symbol}/bars.
_ALPACA_PAGE_LIMIT = 10_000


def _ms_to_rfc3339(ms: int) -> str:
    return _rfc3339(datetime.fromtimestamp(ms / 1000, tz=UTC))


async def fetch_chunk_alpaca(
    client: httpx.AsyncClient,
    *,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    feed: str,
    adjustment: str,
) -> list[dict[str, Any]]:
    """Fetch up to one page of Alpaca bars in ``[start_ms, end_ms]``.

    ``client`` must carry ``base_url=ALPACA_DATA_URL`` + the APCA auth headers.
    Returns the raw bar dicts (``{"t","o","h","l","c","v","n","vw"}``); an
    empty list when the window has no bars (weekend/holiday). Raises
    ``httpx.HTTPStatusError`` on non-2xx (caller handles 429/backoff).
    """
    timeframe = _TIMEFRAME_BY_INTERVAL.get(interval)
    if timeframe is None:
        raise ValueError(f"interval {interval!r} not served by Alpaca; supported: {', '.join(_TIMEFRAME_BY_INTERVAL)}")
    params: dict[str, str | int] = {
        "timeframe": timeframe,
        "start": _ms_to_rfc3339(start_ms),
        "end": _ms_to_rfc3339(end_ms),
        "feed": feed,
        "adjustment": adjustment,
        "limit": _ALPACA_PAGE_LIMIT,
        "sort": "asc",
    }
    resp = await client.get(f"/v2/stocks/{symbol}/bars", params=params)
    resp.raise_for_status()
    bars = resp.json().get("bars")
    return bars if isinstance(bars, list) else []


def _open_ms(bar: dict[str, Any]) -> int:
    return int(datetime.fromisoformat(str(bar["t"]).replace("Z", "+00:00")).timestamp() * 1000)


async def store_chunk_alpaca(
    session: Any,
    bars: list[dict[str, Any]],
    *,
    symbol: str,
    interval: str,
    exchange: str,
    now_ms: int,
    calendar: MarketCalendar,
) -> ChunkOutcome:
    """Map bars via the live adapter, drop the forming bar, INSERT idempotently.

    Returns a :class:`ChunkOutcome` with an accurate ``inserted`` (derived as
    ``attempted − already-present``, since ON CONFLICT DO NOTHING can't report
    the rowcount). A daily bar dated on a non-trading day (bad upstream data)
    is skipped rather than crashing the chunk.
    """
    if not bars:
        return ChunkOutcome(0, 0, 0, 0, None)

    last_open_ms = _open_ms(bars[-1])
    payloads: list[dict[str, Any]] = []
    dropped = 0
    for bar in bars:
        try:
            candle = _from_alpaca_bar(bar, symbol=symbol, interval=interval, exchange=exchange, calendar=calendar)
        except (ValueError, KeyError):
            continue  # non-trading-day daily bar or malformed row — skip, don't crash
        if int(candle.close_time.timestamp() * 1000) > now_ms:
            dropped += 1
            continue
        payloads.append(
            {
                "exchange": exchange,
                "symbol": symbol,
                "interval": interval,
                "open_time": candle.open_time,
                "close_time": candle.close_time,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
                "quote_volume": candle.quote_volume,
                "trade_count": candle.trade_count,
            }
        )

    if not payloads:
        return ChunkOutcome(len(bars), 0, 0, dropped, last_open_ms)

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
    return ChunkOutcome(
        rows_seen=len(bars),
        candles_written_attempt=len(payloads),
        inserted=len(payloads) - int(existing),
        dropped_open=dropped,
        last_open_time_ms=last_open_ms,
    )
