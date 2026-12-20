"""Mock exchange adapter that generates synthetic candle data."""

from __future__ import annotations

import random
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from platform_config import get_clock
from platform_events.payloads.market import CandleClosedPayload
from platform_observability import get_logger

logger = get_logger(__name__)

# Starting prices for synthetic data generation.
_BASE_PRICES: dict[str, float] = {
    "BTC-USDT": 65_000.0,
    "ETH-USDT": 3_500.0,
    "SOL-USDT": 150.0,
}

# Default starting price for unknown symbols.
_DEFAULT_BASE_PRICE: float = 100.0

# Maximum random noise per candle as a fraction of current price.
_NOISE_FRACTION: float = 0.005


class MockExchangeDataAdapter:
    """Generates synthetic candle data for development and testing.

    Produces one candle per symbol/interval combination every
    ``candle_interval_seconds`` seconds, with random walk price movement
    capped at +/-0.5% per candle.
    """

    def __init__(
        self,
        *,
        exchange: str = "mock",
        candle_interval_seconds: int = 2,
    ) -> None:
        self._exchange = exchange
        self._candle_interval_seconds = candle_interval_seconds
        self._current_prices: dict[str, float] = {}
        self._connected = False

    @property
    def exchange(self) -> str:
        """The ``market_data.candles.exchange`` value this adapter writes."""
        return self._exchange

    async def connect(self) -> None:
        """Mark the adapter as connected and initialise price state."""
        self._connected = True
        logger.info("mock_adapter_connected", exchange=self._exchange)

    async def disconnect(self) -> None:
        """Mark the adapter as disconnected."""
        self._connected = False
        self._current_prices.clear()
        logger.info("mock_adapter_disconnected", exchange=self._exchange)

    async def stream_candles(self, symbols: list[str], intervals: list[str]) -> AsyncIterator[CandleClosedPayload]:
        """Yield synthetic candles indefinitely at the configured interval.

        Args:
            symbols: Trading pairs to generate data for.
            intervals: Candle intervals to emit.

        Yields:
            CandleClosedPayload with random walk price data.
        """
        clock = get_clock()

        # Seed initial prices for requested symbols.
        for symbol in symbols:
            if symbol not in self._current_prices:
                self._current_prices[symbol] = _BASE_PRICES.get(symbol, _DEFAULT_BASE_PRICE)

        logger.info(
            "mock_streaming_started",
            symbols=symbols,
            intervals=intervals,
            interval_seconds=self._candle_interval_seconds,
        )

        while self._connected:
            for symbol in symbols:
                for interval in intervals:
                    candle = self._generate_candle(symbol, interval, clock.now())
                    yield candle

            await clock.sleep(self._candle_interval_seconds)

    def _generate_candle(
        self,
        symbol: str,
        interval: str,
        now: datetime,
    ) -> CandleClosedPayload:
        """Generate a single synthetic candle with random walk pricing."""

        base_price = self._current_prices.get(symbol, _DEFAULT_BASE_PRICE)

        # Random walk: drift within +/- NOISE_FRACTION of current price.
        change_pct = random.uniform(-_NOISE_FRACTION, _NOISE_FRACTION)
        new_price = base_price * (1.0 + change_pct)

        # Build OHLC with intra-candle variation.
        open_price = base_price
        close_price = new_price
        high_price = max(open_price, close_price) * (1.0 + random.uniform(0, _NOISE_FRACTION / 2))
        low_price = min(open_price, close_price) * (1.0 - random.uniform(0, _NOISE_FRACTION / 2))

        # Volume scales with the base price to stay realistic.
        volume = random.uniform(0.5, 50.0) * (base_price / 1000.0)
        quote_volume = volume * (open_price + close_price) / 2.0
        trade_count = random.randint(50, 5000)

        # Update current price for next candle.
        self._current_prices[symbol] = new_price

        interval_seconds = self._candle_interval_seconds
        open_time = now - timedelta(seconds=interval_seconds)
        close_time = now

        return CandleClosedPayload(
            symbol=symbol,
            interval=interval,
            open=Decimal(str(round(open_price, 8))),
            high=Decimal(str(round(high_price, 8))),
            low=Decimal(str(round(low_price, 8))),
            close=Decimal(str(round(close_price, 8))),
            volume=Decimal(str(round(volume, 8))),
            quote_volume=Decimal(str(round(quote_volume, 8))),
            trade_count=trade_count,
            open_time=open_time,
            close_time=close_time,
            exchange=self._exchange,
        )

    async def get_health(self) -> dict[str, Any]:
        """Return mock adapter health — always healthy when connected."""
        status = "healthy" if self._connected else "down"
        return {
            "exchange": self._exchange,
            "status": status,
            "latency_ms": 1,
            "error_rate_1m": 0.0,
        }
