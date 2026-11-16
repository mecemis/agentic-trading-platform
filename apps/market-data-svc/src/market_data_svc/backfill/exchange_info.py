"""Binance symbol validation via exchangeInfo (perp + spot), TTL-cached.

Before any backfill job is created the command API validates the requested
symbol against Binance's live exchange metadata: it must exist and be TRADING.
This blocks jobs for delisted/typo'd symbols up front instead of failing chunk
by chunk. For perp, ``onboardDate`` gives the earliest listing time used by the
``max_history`` mode.

Parsing is pure (``parse_symbol_info`` / ``validate``) so it's unit-testable
without network; the client wraps it with a shared httpx call + TTL cache.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from market_data_svc.backfill.fetcher import BinanceEndpoint, endpoint_for, to_binance_symbol

_EXCHANGE_INFO_PATH = {
    "perp": "/fapi/v1/exchangeInfo",
    "spot": "/api/v3/exchangeInfo",
}


@dataclass(frozen=True)
class SymbolInfo:
    """Live Binance metadata for one symbol."""

    symbol: str  # platform dashed form, e.g. BTC-USDT
    binance_symbol: str  # flat form, e.g. BTCUSDT
    market_type: str  # perp | spot
    status: str  # Binance status string, e.g. TRADING
    is_tradable: bool
    onboard_time: datetime | None  # earliest listing (perp only); None for spot


@dataclass(frozen=True)
class SymbolValidation:
    """Result of validating a symbol against exchangeInfo."""

    valid: bool
    reason: str | None
    info: SymbolInfo | None


def parse_symbol_info(
    exchange_info: dict[str, Any],
    *,
    market_type: str,
    symbol: str,
) -> SymbolInfo | None:
    """Find ``symbol`` in a Binance exchangeInfo payload. None if absent."""
    binance_symbol = to_binance_symbol(symbol)
    for entry in exchange_info.get("symbols", []):
        if entry.get("symbol") == binance_symbol:
            status = str(entry.get("status", "UNKNOWN"))
            onboard_ms = entry.get("onboardDate")
            onboard = (
                datetime.fromtimestamp(int(onboard_ms) / 1000, tz=UTC)
                if isinstance(onboard_ms, (int, float)) and onboard_ms
                else None
            )
            return SymbolInfo(
                symbol=symbol.strip().upper(),
                binance_symbol=binance_symbol,
                market_type=market_type,
                status=status,
                is_tradable=status == "TRADING",
                onboard_time=onboard,
            )
    return None


def validate(exchange_info: dict[str, Any], *, market_type: str, symbol: str) -> SymbolValidation:
    """Pure validation: exists + TRADING."""
    info = parse_symbol_info(exchange_info, market_type=market_type, symbol=symbol)
    if info is None:
        return SymbolValidation(valid=False, reason=f"{symbol} not listed on Binance {market_type}", info=None)
    if not info.is_tradable:
        return SymbolValidation(
            valid=False,
            reason=f"{symbol} is not tradable on Binance {market_type} (status={info.status})",
            info=info,
        )
    return SymbolValidation(valid=True, reason=None, info=info)


class ExchangeInfoClient:
    """Fetches + caches Binance exchangeInfo per market type with a TTL.

    The cache spares Binance a full exchangeInfo download per validation (the
    payload is large and rarely changes). ``now_fn`` is injectable for tests.
    """

    def __init__(self, *, ttl_seconds: float = 3600.0, request_timeout_s: float = 5.0) -> None:
        self._ttl = ttl_seconds
        self._timeout = request_timeout_s
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, market_type: str) -> asyncio.Lock:
        return self._locks.setdefault(market_type, asyncio.Lock())

    async def _fetch(self, endpoint: BinanceEndpoint, market_type: str) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=endpoint.base_url, timeout=self._timeout) as client:
            resp = await client.get(_EXCHANGE_INFO_PATH[market_type])
            resp.raise_for_status()
            return resp.json()  # type: ignore[no-any-return]

    async def get(self, market_type: str, *, monotonic: float) -> dict[str, Any]:
        """Return cached-or-fetched exchangeInfo. ``monotonic`` = time.monotonic()."""
        endpoint = endpoint_for(market_type)
        async with self._lock(market_type):
            cached = self._cache.get(market_type)
            if cached is not None and (monotonic - cached[0]) < self._ttl:
                return cached[1]
            data = await self._fetch(endpoint, market_type)
            self._cache[market_type] = (monotonic, data)
            return data

    async def validate_symbol(self, *, market_type: str, symbol: str, monotonic: float) -> SymbolValidation:
        data = await self.get(market_type, monotonic=monotonic)
        return validate(data, market_type=market_type, symbol=symbol)
