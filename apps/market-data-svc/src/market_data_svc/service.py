"""Market data ingestion and publishing service."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from market_data_svc.candle_query import fetch_recent_symbols
from market_data_svc.models import Candle, ExchangeHealth
from platform_config import get_clock
from platform_config.database import get_session
from platform_events.envelope import EventEnvelope, TradingEnv
from platform_events.payloads.market import (
    CandleClosedPayload,
    ExchangeHealthPayload,
)
from platform_events.subjects import Subjects
from platform_observability import get_logger

if TYPE_CHECKING:
    from market_data_svc.adapters.base import ExchangeDataAdapter
    from platform_config.nats_client import NatsBus

logger = get_logger(__name__)

# How often to publish exchange health events (seconds).
_HEALTH_PUBLISH_INTERVAL_S: int = 30


class MarketDataService:
    """Streams candles from an exchange adapter, persists them, and publishes events.

    Responsibilities:
        - Stream candle data from the configured adapter.
        - Persist each closed candle to PostgreSQL.
        - Publish CandleClosedPayload events on NATS JetStream.
        - Periodically publish ExchangeHealthPayload events.
    """

    def __init__(
        self,
        *,
        adapter: ExchangeDataAdapter,
        nats_bus: NatsBus,
        trading_env: TradingEnv,
        symbols: list[str],
        intervals: list[str],
        auto_track_enabled: bool = False,
        symbol_refresh_interval_s: float = 300.0,
        auto_track_max_age_days: float = 7.0,
        symbol_source: Callable[[], Awaitable[list[str]]] | None = None,
    ) -> None:
        self._adapter = adapter
        self._nats_bus = nats_bus
        self._trading_env = trading_env
        # Owned mutable list: the adapter iterates a snapshot of this each poll
        # cycle, so mutating it in place (auto-tracking) reshapes the live set
        # without a restart. ``_base_symbols`` are always tracked.
        self._base_symbols = list(symbols)
        self._symbols = list(symbols)
        self._intervals = intervals
        self._auto_track_enabled = auto_track_enabled
        self._symbol_refresh_interval_s = symbol_refresh_interval_s
        self._auto_track_max_age_days = auto_track_max_age_days
        # Where the tracked set comes from when auto-tracking is on. The default
        # — pairs with fresh candles — answers "what is already flowing", which
        # is the right question for crypto but useless for equities: a name the
        # scanner just surfaced has no candles at all, which is precisely why it
        # needs to be adopted. Equities inject a source that reads intent
        # (watchlist, scanner ranking) rather than history.
        self._symbol_source = symbol_source
        self._running = False
        self._tasks: list[asyncio.Task[Any]] = []

    async def start(self) -> None:
        """Connect the adapter and launch background streaming tasks."""
        if self._running:
            logger.warning("market_data_service_already_running")
            return

        self._running = True
        await self._adapter.connect()

        # Adopt recently-backfilled pairs BEFORE the first poll so they stream
        # from the very first cycle (not only after the first refresh tick).
        if self._auto_track_enabled:
            await self._refresh_symbols()

        candle_task = asyncio.create_task(self._stream_candles(), name="market-data-candle-stream")
        health_task = asyncio.create_task(self._publish_health_loop(), name="market-data-health-loop")
        self._tasks = [candle_task, health_task]
        if self._auto_track_enabled:
            self._tasks.append(asyncio.create_task(self._refresh_symbols_loop(), name="market-data-symbol-refresh"))

        logger.info(
            "market_data_service_started",
            symbols=self._symbols,
            intervals=self._intervals,
            auto_track=self._auto_track_enabled,
        )

    async def _refresh_symbols_loop(self) -> None:
        """Periodically re-adopt recently-backfilled pairs into the live set."""
        clock = get_clock()
        try:
            while self._running:
                await clock.sleep(self._symbol_refresh_interval_s)
                if not self._running:
                    break
                await self._refresh_symbols()
        except asyncio.CancelledError:
            logger.debug("symbol_refresh_cancelled")

    async def _refresh_symbols(self) -> None:
        """Recompute the tracked set and reshape it in place.

        In-place mutation is the point: the candle-stream adapter holds a
        reference to the same list, so the change lands on its next poll cycle
        with no restart.
        """
        if self._symbol_source is not None:
            try:
                target = await self._symbol_source()
            except Exception:
                logger.exception("symbol_source_failed")
                return
            if not target:
                # An empty answer is "the source could not tell", not "track
                # nothing" — dropping every symbol on a transient miss would
                # stop ingestion silently.
                logger.warning("symbol_source_empty", exchange=self._adapter.exchange)
                return
            self._apply_symbol_target(target)
            return

        clock = get_clock()
        track_interval = self._intervals[0] if self._intervals else "1m"
        since = clock.now() - timedelta(days=self._auto_track_max_age_days)
        try:
            async with get_session() as session:
                recent = await fetch_recent_symbols(
                    session,
                    exchange=self._adapter.exchange,
                    interval=track_interval,
                    since=since,
                )
        except Exception:
            logger.exception("symbol_refresh_query_failed")
            return

        self._apply_symbol_target(sorted(set(self._base_symbols) | set(recent)))

    def _apply_symbol_target(self, target: list[str]) -> None:
        """Swap the live symbol list to ``target`` and say what changed."""
        current = list(self._symbols)
        if target == current:
            return

        added = sorted(set(target) - set(current))
        removed = sorted(set(current) - set(target))
        # In-place mutation: the adapter holds a reference to this same list.
        self._symbols[:] = target
        logger.info(
            "market_data_symbols_refreshed",
            count=len(target),
            added=added,
            removed=removed,
        )

    async def stop(self) -> None:
        """Gracefully shut down streaming and disconnect the adapter."""
        if not self._running:
            return

        self._running = False

        for task in self._tasks:
            task.cancel()

        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

        await self._adapter.disconnect()
        logger.info("market_data_service_stopped")

    async def _stream_candles(self) -> None:
        """Consume candles from the adapter, persist and publish each one."""
        try:
            async for candle_payload in self._adapter.stream_candles(self._symbols, self._intervals):
                if not self._running:
                    break

                await self._persist_candle(candle_payload)
                await self._publish_candle(candle_payload)

        except asyncio.CancelledError:
            logger.debug("candle_stream_cancelled")
        except Exception:
            logger.exception("candle_stream_error")

    async def _persist_candle(self, payload: CandleClosedPayload) -> None:
        """Write a candle record to PostgreSQL."""
        clock = get_clock()
        try:
            async with get_session() as session:
                candle = Candle(
                    exchange=payload.exchange,
                    symbol=payload.symbol,
                    interval=payload.interval,
                    open_time=payload.open_time,
                    close_time=payload.close_time,
                    open=payload.open,
                    high=payload.high,
                    low=payload.low,
                    close=payload.close,
                    volume=payload.volume,
                    quote_volume=payload.quote_volume,
                    trade_count=payload.trade_count,
                    created_at=clock.now(),
                )
                session.add(candle)
        except Exception:
            logger.exception(
                "candle_persist_error",
                symbol=payload.symbol,
                interval=payload.interval,
            )

    async def _publish_candle(self, payload: CandleClosedPayload) -> None:
        """Wrap candle payload in an EventEnvelope and publish to NATS."""
        subject = Subjects.CANDLE_CLOSED.format(symbol=payload.symbol, interval=payload.interval)
        envelope = EventEnvelope.create(
            event_type="market.candle.closed",
            source="market-data-svc",
            environment=self._trading_env,
            payload=payload.model_dump(mode="json"),
        )
        try:
            await self._nats_bus.publish_event(subject, envelope)
            logger.debug(
                "candle_published",
                symbol=payload.symbol,
                interval=payload.interval,
                close=str(payload.close),
            )
        except Exception:
            logger.exception(
                "candle_publish_error",
                symbol=payload.symbol,
                interval=payload.interval,
            )

    async def _publish_health_loop(self) -> None:
        """Periodically query adapter health and publish events."""
        clock = get_clock()
        try:
            while self._running:
                await self._publish_health()
                await clock.sleep(_HEALTH_PUBLISH_INTERVAL_S)
        except asyncio.CancelledError:
            logger.debug("health_loop_cancelled")
        except Exception:
            logger.exception("health_loop_error")

    async def _publish_health(self) -> None:
        """Query the adapter for health and publish + persist the result."""
        clock = get_clock()
        try:
            health_data = await self._adapter.get_health()
            health_payload = ExchangeHealthPayload(
                exchange=health_data["exchange"],
                status=health_data["status"],
                latency_ms=health_data["latency_ms"],
                error=health_data.get("error"),
                timestamp=clock.now(),
            )

            # Persist health record.
            try:
                async with get_session() as session:
                    record = ExchangeHealth(
                        exchange=health_payload.exchange,
                        status=health_payload.status,
                        latency_ms=health_payload.latency_ms,
                        error_rate_1m=health_data.get("error_rate_1m", 0.0),
                        checked_at=health_payload.timestamp,
                    )
                    session.add(record)
            except Exception:
                logger.exception("health_persist_error", exchange=health_payload.exchange)

            # Publish health event to NATS.
            envelope = EventEnvelope.create(
                event_type="market.exchange.health",
                source="market-data-svc",
                environment=self._trading_env,
                payload=health_payload.model_dump(mode="json"),
            )
            await self._nats_bus.publish_event(
                f"market.exchange.health.{health_payload.exchange}",
                envelope,
            )
            logger.debug(
                "health_published",
                exchange=health_payload.exchange,
                status=health_payload.status,
            )
        except Exception:
            logger.exception("health_publish_error")
