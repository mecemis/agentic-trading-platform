"""Binance USDT-M klines REST adapter for market-data-svc.

Real-market-data alternative to ``MockExchangeDataAdapter``. Polls
Binance's public ``/fapi/v1/klines`` endpoint (no auth) at a fixed
interval, normalizes the array response into ``CandleClosedPayload``,
and yields each newly-closed candle exactly once across the lifetime
of the adapter.

Scope is deliberately minimum (see
``docs/runbooks/supervised-testnet-run-2-and-real-market-data.md`` §2):

* REST polling, not websockets — keeps the dependency surface small
  and the failure modes obvious; supervised-mode operators care more
  about correctness than sub-second latency.
* Mainnet by default (real prices). Set ``use_testnet=True`` to flip
  to ``testnet.binancefuture.com`` — useful for end-to-end paper
  shakedowns where you want the data path on Binance infra without
  diverging from a "real" market regime.
* Klines only. Tickers / orderbook / funding payloads exist in
  ``platform_events.payloads.market`` but no downstream service
  currently consumes them; adding them is out of scope here.

Symbol mapping
--------------
Internal symbols use the dashed form (``BTC-USDT``) — that's what the
seed data, strategy registry, and live-execution adapter all agree on.
Binance has no dash. The translation happens only at the I/O boundary
inside this adapter; ``CandleClosedPayload.symbol`` is always published
in the dashed form so downstream services see no exchange-specific
shape.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from platform_config import get_clock
from platform_events.payloads.market import CandleClosedPayload
from platform_observability import get_logger

logger = get_logger(__name__)


#: Public mainnet base URL for Binance USDT-M futures.
BINANCE_FAPI_MAINNET = "https://fapi.binance.com"
#: Public testnet base URL for Binance USDT-M futures.
BINANCE_FAPI_TESTNET = "https://testnet.binancefuture.com"

#: REST limit for /fapi/v1/klines: we only need the last closed candle
#: plus the still-open one for dedup. Keeping limit small minimizes
#: response size and the chance of the rate-limit weight ticking up.
_KLINES_LIMIT: int = 2

#: Health classification thresholds. Errors are tracked in a small
#: sliding window of recent poll cycles.
_HEALTH_WINDOW: int = 20
_DEGRADED_ERROR_RATE: float = 0.2
_DOWN_ERROR_RATE: float = 0.5


def _to_binance_symbol(symbol: str) -> str:
    """Translate the platform's dashed symbol to Binance's flat form."""
    return symbol.replace("-", "")


def _from_binance_kline(raw: list[Any], symbol: str, interval: str, exchange: str) -> CandleClosedPayload:
    """Convert one Binance klines array entry into ``CandleClosedPayload``.

    Binance kline rows are positional arrays:
        [open_time_ms, open, high, low, close, volume,
         close_time_ms, quote_volume, trade_count, ...].
    Indices 9–11 (taker_buy_volume / taker_buy_quote_volume / ignore)
    are not exposed via ``CandleClosedPayload`` and are dropped.
    """
    open_time = datetime.fromtimestamp(raw[0] / 1000, tz=UTC)
    close_time = datetime.fromtimestamp(raw[6] / 1000, tz=UTC)
    return CandleClosedPayload(
        symbol=symbol,
        interval=interval,
        open=Decimal(str(raw[1])),
        high=Decimal(str(raw[2])),
        low=Decimal(str(raw[3])),
        close=Decimal(str(raw[4])),
        volume=Decimal(str(raw[5])),
        quote_volume=Decimal(str(raw[7])),
        trade_count=int(raw[8]),
        open_time=open_time,
        close_time=close_time,
        exchange=exchange,
    )


class BinanceKlinesAdapter:
    """REST-polling implementation of the ``ExchangeDataAdapter`` Protocol.

    Implements the same surface as ``MockExchangeDataAdapter``:

    * ``connect()`` — opens an httpx client.
    * ``disconnect()`` — closes the client.
    * ``stream_candles(symbols, intervals)`` — infinite async iterator;
      polls every ``poll_interval_s`` seconds, yields each newly-closed
      candle once.
    * ``get_health()`` — derives ``healthy / degraded / down`` from the
      recent error rate.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        use_testnet: bool = False,
        request_timeout_s: float = 5.0,
        poll_interval_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if base_url is None:
            base_url = BINANCE_FAPI_TESTNET if use_testnet else BINANCE_FAPI_MAINNET
        self._base_url = base_url.rstrip("/")
        self._use_testnet = use_testnet
        self._request_timeout_s = request_timeout_s
        self._poll_interval_s = poll_interval_s
        # Test seam: pass an httpx.MockTransport in unit tests.
        self._transport = transport
        self._exchange = "binance-testnet" if use_testnet else "binance"
        self._client: httpx.AsyncClient | None = None
        self._connected = False
        # Per-pair last yielded close_time. Used to dedup across polls.
        self._last_close_time: dict[tuple[str, str], datetime] = {}
        # Sliding window of recent poll outcomes (1=ok, 0=error).
        self._recent_outcomes: list[int] = []
        self._last_latency_ms: int = 0

    @property
    def exchange(self) -> str:
        """The ``market_data.candles.exchange`` value this adapter writes."""
        return self._exchange

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Open the HTTP client. Idempotent."""
        if self._connected:
            return
        client_kwargs: dict[str, Any] = {
            "base_url": self._base_url,
            "timeout": self._request_timeout_s,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        self._client = httpx.AsyncClient(**client_kwargs)
        self._connected = True
        logger.info(
            "binance_klines_adapter_connected",
            base_url=self._base_url,
            use_testnet=self._use_testnet,
        )

    async def disconnect(self) -> None:
        """Close the HTTP client. Idempotent."""
        if not self._connected:
            return
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._connected = False
        self._last_close_time.clear()
        logger.info("binance_klines_adapter_disconnected")

    # ------------------------------------------------------------------
    # Streaming
    # ------------------------------------------------------------------

    async def stream_candles(self, symbols: list[str], intervals: list[str]) -> AsyncIterator[CandleClosedPayload]:
        """Yield one ``CandleClosedPayload`` per newly-closed candle.

        The iterator runs until the adapter is disconnected. Within each
        iteration, every ``(symbol, interval)`` pair is polled; only
        candles with ``close_time <= clock.now()`` (i.e. fully closed)
        AND a ``close_time`` strictly after the last yielded one for
        that pair are emitted. This makes the polling at-most-once per
        candle — restarts that overlap a poll window cannot double-emit
        the same candle within a single adapter lifetime.
        """
        if not self._connected:
            raise RuntimeError("BinanceKlinesAdapter.stream_candles called before connect()")

        clock = get_clock()
        logger.info(
            "binance_klines_streaming_started",
            symbols=symbols,
            intervals=intervals,
            poll_interval_s=self._poll_interval_s,
        )

        while self._connected:
            # Snapshot per cycle: the service may mutate the shared symbol
            # list in place (auto-tracking newly-backfilled pairs) between
            # polls, so iterate a copy to stay safe if it changes mid-cycle.
            for symbol in list(symbols):
                for interval in intervals:
                    async for candle in self._poll_pair(symbol, interval):
                        yield candle
            # Sleep AFTER processing all pairs so the per-poll wall-clock
            # stays predictable. Using clock.sleep keeps SimulationClock
            # tests deterministic.
            await clock.sleep(self._poll_interval_s)

    async def _poll_pair(self, symbol: str, interval: str) -> AsyncIterator[CandleClosedPayload]:
        """Fetch the latest klines for one pair and yield new ones."""
        clock = get_clock()
        binance_symbol = _to_binance_symbol(symbol)
        params = {
            "symbol": binance_symbol,
            "interval": interval,
            "limit": _KLINES_LIMIT,
        }
        started = clock.now()
        try:
            assert self._client is not None  # connected ⇒ client exists
            resp = await self._client.get("/fapi/v1/klines", params=params)
            resp.raise_for_status()
            rows: list[list[Any]] = resp.json()
        except Exception as exc:  # noqa: BLE001 — log + record, never crash the stream
            self._record_outcome(success=False)
            logger.warning(
                "binance_klines_poll_failed",
                symbol=symbol,
                interval=interval,
                error=str(exc),
                # ``str(exc)`` is empty for several httpx exception types
                # (notably ConnectTimeout). Without ``error_type`` the
                # log line is uninformative for the most common transient
                # network failures. Match funding_rate_ingester's pattern.
                error_type=type(exc).__name__,
            )
            return

        latency_ms = int((clock.now() - started).total_seconds() * 1000)
        self._last_latency_ms = max(latency_ms, 0)
        self._record_outcome(success=True)

        now = clock.now()
        key = (symbol, interval)
        last_seen = self._last_close_time.get(key)

        for raw in rows:
            try:
                candle = _from_binance_kline(raw, symbol=symbol, interval=interval, exchange=self._exchange)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "binance_klines_parse_failed",
                    symbol=symbol,
                    interval=interval,
                    error=str(exc),
                )
                continue

            # Skip the still-open candle (close_time in the future).
            if candle.close_time > now:
                continue

            # Dedup: only yield when we've moved past the last seen
            # close_time. The first poll after startup yields the most
            # recent closed candle for that pair.
            if last_seen is not None and candle.close_time <= last_seen:
                continue

            self._last_close_time[key] = candle.close_time
            last_seen = candle.close_time
            yield candle

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------

    def _record_outcome(self, *, success: bool) -> None:
        """Record one poll outcome in the sliding window."""
        self._recent_outcomes.append(1 if success else 0)
        if len(self._recent_outcomes) > _HEALTH_WINDOW:
            self._recent_outcomes = self._recent_outcomes[-_HEALTH_WINDOW:]

    def _error_rate(self) -> float:
        if not self._recent_outcomes:
            return 0.0
        errors = sum(1 for x in self._recent_outcomes if x == 0)
        return errors / len(self._recent_outcomes)

    async def get_health(self) -> dict:
        """Return adapter health derived from the recent error rate."""
        if not self._connected:
            return {
                "exchange": self._exchange,
                "status": "down",
                "latency_ms": 0,
                "error_rate_1m": 0.0,
            }
        rate = self._error_rate()
        if rate >= _DOWN_ERROR_RATE:
            status = "down"
        elif rate >= _DEGRADED_ERROR_RATE:
            status = "degraded"
        else:
            status = "healthy"
        return {
            "exchange": self._exchange,
            "status": status,
            "latency_ms": self._last_latency_ms,
            "error_rate_1m": rate,
        }
