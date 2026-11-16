"""Base exchange data adapter protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from platform_events.payloads.market import CandleClosedPayload


class ExchangeDataAdapter(Protocol):
    """Protocol for exchange market data sources.

    Implementations must provide methods to connect, disconnect, stream
    candle data, and report adapter health. The protocol enables swapping
    between mock, historical replay, and live exchange adapters without
    changing the service layer.
    """

    @property
    def exchange(self) -> str:
        """The ``market_data.candles.exchange`` value this adapter writes."""
        ...

    async def connect(self) -> None:
        """Establish connection to the data source."""
        ...

    async def disconnect(self) -> None:
        """Gracefully close the data source connection."""
        ...

    def stream_candles(self, symbols: list[str], intervals: list[str]) -> AsyncIterator[CandleClosedPayload]:
        """Yield candle payloads as they close.

        Implementations are async generator functions; the protocol
        therefore declares a plain ``def`` returning ``AsyncIterator``
        (an ``async def`` stub would instead mean "coroutine returning
        an iterator" and reject every conforming implementation).

        Args:
            symbols: Trading pairs to subscribe to (e.g. ["BTC-USDT"]).
            intervals: Candle intervals to stream (e.g. ["1m", "5m"]).

        Yields:
            CandleClosedPayload for each closed candle.
        """
        ...

    async def get_health(self) -> dict[str, Any]:
        """Return adapter health information.

        Returns:
            Dict with at minimum "exchange", "status", and "latency_ms" keys.
        """
        ...
