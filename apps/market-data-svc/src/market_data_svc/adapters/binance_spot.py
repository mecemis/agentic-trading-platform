"""Binance SPOT klines REST adapter.

Phase 3 Family 2 (perp-vs-spot basis) needs SPOT klines to pair against
the perp candles already in ``market_data.candles``. This adapter is
deliberately minimal — batch-fetch only, no streaming — because the
diagnostic + BT path only ever needs historical bars.

Compared with ``binance.py`` (USDT-M futures adapter):

* Endpoint: ``https://api.binance.com/api/v3/klines`` (spot REST) instead
  of ``https://fapi.binance.com/fapi/v1/klines`` (perp REST).
* Symbol convention: same (``BTCUSDT`` flat form; we translate from the
  platform's dashed ``BTC-USDT``).
* Row schema: same positional array shape as perp klines.

Storage convention (resolved without DDL): rows go into the existing
``market_data.candles`` table with ``exchange='binance_spot'``. The
unique constraint ``(exchange, symbol, interval, open_time)`` keeps
spot and perp rows separate without altering the schema.

Live streaming is intentionally NOT implemented here. If a future v2
needs continuous spot ingest, it should follow the ``BinanceKlinesAdapter``
streaming pattern in ``binance.py`` rather than extending this batch
class.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx

#: Public mainnet base URL for Binance SPOT REST API.
BINANCE_SPOT_MAINNET = "https://api.binance.com"
#: Public klines endpoint path.
SPOT_KLINES_PATH = "/api/v3/klines"
#: Binance per-call maximum for /api/v3/klines.
SPOT_KLINES_LIMIT = 1000

#: Storage value for ``market_data.candles.exchange`` — keeps spot rows
#: distinct from the ``binance`` (perp) rows.
SPOT_EXCHANGE = "binance_spot"

#: Interval string to milliseconds — same map perp klines use.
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


def to_binance_spot_symbol(symbol: str) -> str:
    """Translate the platform's dashed symbol to Binance's flat form.

    Spot uses the same symbol convention as perp on Binance — both
    ``BTCUSDT``, ``ETHUSDT``, etc. The dashed form is platform-only.
    """
    return symbol.replace("-", "")


async def fetch_spot_klines_chunk(
    client: httpx.AsyncClient,
    *,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    limit: int = SPOT_KLINES_LIMIT,
) -> list[list[Any]]:
    """Fetch up to ``limit`` spot klines in ``[start_ms, end_ms]``.

    ``client`` should be an ``httpx.AsyncClient`` with ``base_url`` set
    to :data:`BINANCE_SPOT_MAINNET` (or a test transport for unit tests).
    The endpoint accepts inclusive bounds on both ends; we don't perform
    any de-duplication here, so callers must advance their cursor past
    the LAST returned ``open_time`` to avoid double-fetching the boundary.

    Returns the raw JSON list (positional rows). Caller decides whether
    to parse, store, or just count.

    Raises ``httpx.HTTPStatusError`` on non-2xx — callers should catch
    (most commonly 429 rate limit or 451 region-blocked) and decide
    whether to retry or abort.
    """
    params = {
        "symbol": to_binance_spot_symbol(symbol),
        "interval": interval,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": limit,
    }
    resp = await client.get(SPOT_KLINES_PATH, params=params)
    resp.raise_for_status()
    return resp.json()  # type: ignore[no-any-return]


def parse_spot_kline(raw: list[Any], *, symbol: str, interval: str) -> dict[str, Any]:
    """Map one spot klines row to a candle dict suitable for INSERT.

    Same positional array shape as perp klines::

        [open_time_ms, open, high, low, close, volume,
         close_time_ms, quote_volume, trade_count, ...].

    The returned dict matches the column names of ``market_data.candles``
    so it can be passed directly to a parameterized INSERT.
    """
    from datetime import UTC
    from datetime import datetime as _dt

    return {
        "exchange": SPOT_EXCHANGE,
        "symbol": symbol,
        "interval": interval,
        "open_time": _dt.fromtimestamp(raw[0] / 1000, tz=UTC),
        "close_time": _dt.fromtimestamp(raw[6] / 1000, tz=UTC),
        "open": Decimal(str(raw[1])),
        "high": Decimal(str(raw[2])),
        "low": Decimal(str(raw[3])),
        "close": Decimal(str(raw[4])),
        "volume": Decimal(str(raw[5])),
        "quote_volume": Decimal(str(raw[7])),
        "trade_count": int(raw[8]),
    }
