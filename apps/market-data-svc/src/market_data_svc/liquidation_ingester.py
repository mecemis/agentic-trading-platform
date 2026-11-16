"""Realised forced-liquidation ingestion, multi-venue.

Two venues are supported because neither is universally reachable or
universally good:

**Bybit** (``allLiquidation.{symbol}``, the default) publishes *every*
liquidation. It replaced the deprecated ``liquidation`` topic precisely to lift
the old one-message-per-symbol-per-second cap, so its notional is a true count
rather than a floor. Cost: it is per-symbol subscribe, so the universe size
shows up here as a subscription list.

**Binance** (``!forceOrder@arr``) is venue-wide on a single connection — a much
cheaper shape — but Binance throttles it to one message per symbol per second,
so it *undercounts during cascades*, which is exactly when the feed matters. It
is also, as of 2026-08-07, unreachable from the production node: the
``fstream.binance.com`` WS edge completes the upgrade handshake and then
delivers nothing (verified against a ``btcusdt@aggTrade`` control that likewise
went silent, while Binance *spot* WS and Bybit WS both streamed normally from
the same host). ``_check_silence`` exists to make that failure loud instead of
invisible.

**The side conventions are inverted between the two venues**, which is why this
module normalises to ``liquidated_position`` ('long' | 'short' — the position
that died) rather than passing an exchange's raw side field through:

    Binance ``S`` = liquidation ENGINE order side → SELL closes a LONG.
    Bybit   ``S`` = POSITION side                → Buy  means a LONG died.

Migration 0046 stores the normalised answer; each parser below owns exactly one
venue's convention. Consumers MUST filter ``exchange`` — rows are not
interchangeable across venues (same discipline as ``kline_taker_flow``).

Design otherwise mirrors the other market-data workers (``FundingRateIngester``,
``DerivativesDataIngester``): tasks owned by the service lifespan, never raising
out of the loop, platform clock for sleeps. It differs in being push-driven, so
it buffers and flushes in batches — a cascade can deliver hundreds of messages
per second and a session-per-event would exhaust the connection pool.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import websockets
from sqlalchemy import text

from market_data_svc.binance_symbols import from_binance_symbol
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

BINANCE_FSTREAM_DEFAULT = "wss://fstream.binance.com"
BYBIT_LINEAR_STREAM_DEFAULT = "wss://stream.bybit.com/v5/public/linear"

_FORCE_ORDER_STREAM = "!forceOrder@arr"

#: Only fully-filled Binance force orders are real liquidations; partials are
#: interim states of the same event and would fight the unique index.
_FILLED_STATUS = "FILLED"

#: Bybit caps subscription args per frame; chunk the universe to stay under it.
_BYBIT_SUBSCRIBE_CHUNK = 10

_INSERT_SQL = text(
    """
    INSERT INTO market_data.liquidations (exchange, symbol, ts, liquidated_position, price, qty)
    VALUES (:exchange, :symbol, TO_TIMESTAMP(:ts_ms / 1000.0) AT TIME ZONE 'UTC',
            :liquidated_position, :price, :qty)
    ON CONFLICT (exchange, symbol, ts, liquidated_position, price, qty) DO NOTHING
    """
)


def _row(
    *, exchange: str, symbol: str, ts_ms: int, position: str, price: Decimal, qty: Decimal
) -> dict[str, Any] | None:
    """Build INSERT params, rejecting economically meaningless events."""
    if price <= 0 or qty <= 0:
        return None
    return {
        "exchange": exchange,
        "symbol": symbol,
        "ts_ms": ts_ms,
        "liquidated_position": position,
        "price": price,
        "qty": qty,
    }


def parse_binance_force_order(payload: dict[str, Any], *, exchange: str) -> list[dict[str, Any]]:
    """Map one ``!forceOrder@arr`` frame to INSERT params. Empty list when unusable.

    Payload shape::

        {"e": "forceOrder", "E": 1568014460893,
         "o": {"s": "BTCUSDT", "S": "SELL", "o": "LIMIT", "f": "IOC",
               "q": "0.014", "p": "9910", "ap": "9910", "X": "FILLED",
               "l": "0.014", "z": "0.014", "T": 1568014460893}}

    Price comes from ``ap`` (average fill), not ``p`` (the order's limit, which
    on a liquidation is the bankruptcy price and overstates what traded).
    Quantity is ``z`` (filled accumulated), not ``q`` (original) — an order can
    fill for less than it asked.

    ``S`` is the liquidation engine's side, so it inverts: SELL closed a LONG.

    Pure and total: malformed input yields [] rather than raising, so one bad
    frame can never break the stream loop.
    """
    order = payload.get("o")
    if not isinstance(order, dict):
        return []
    if str(order.get("X", "")).upper() != _FILLED_STATUS:
        return []

    symbol = from_binance_symbol(str(order.get("s", "")))
    if symbol is None:
        return []

    side = str(order.get("S", "")).upper()
    if side not in ("BUY", "SELL"):
        return []
    position = "short" if side == "BUY" else "long"

    try:
        price = Decimal(str(order["ap"]))
        qty = Decimal(str(order["z"]))
        ts_ms = int(order["T"])
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return []

    row = _row(exchange=exchange, symbol=symbol, ts_ms=ts_ms, position=position, price=price, qty=qty)
    return [row] if row is not None else []


def parse_bybit_all_liquidation(payload: dict[str, Any], *, exchange: str) -> list[dict[str, Any]]:
    """Map one ``allLiquidation.{symbol}`` frame to INSERT params (0..n rows).

    Payload shape::

        {"topic": "allLiquidation.ROSEUSDT", "type": "snapshot", "ts": 1739502303204,
         "data": [{"T": 1739502302929, "s": "ROSEUSDT", "S": "Sell",
                   "v": "20000", "p": "0.04499"}]}

    ``S`` is the POSITION side — ``Buy`` means a LONG was liquidated. This is the
    exact opposite of Binance's field, hence the normalisation.

    ``p`` is Bybit's *bankruptcy* price, not an average fill, so notional here is
    marginally more pessimistic than Binance's. Both are order-of-magnitude
    measures of forced-closure pressure; neither is a settlement figure.

    Unlike Binance, one frame can carry several liquidations, so this returns a
    list and skips only the individual entries that are unusable.
    """
    entries = payload.get("data")
    if not isinstance(entries, list):
        return []

    rows: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        symbol = from_binance_symbol(str(entry.get("s", "")))  # Bybit linear uses the same flat form
        if symbol is None:
            continue
        side = str(entry.get("S", "")).lower()
        if side not in ("buy", "sell"):
            continue
        position = "long" if side == "buy" else "short"
        try:
            price = Decimal(str(entry["p"]))
            qty = Decimal(str(entry["v"]))
            ts_ms = int(entry["T"])
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        row = _row(exchange=exchange, symbol=symbol, ts_ms=ts_ms, position=position, price=price, qty=qty)
        if row is not None:
            rows.append(row)
    return rows


@dataclass(frozen=True)
class LiquidationSource:
    """Everything venue-specific about one liquidation feed.

    ``symbol_source`` is a callable rather than a fixed list because the scan
    universe is refreshed daily and a subscription frozen at process start
    would go on watching yesterday's symbols. Binance ignores it entirely —
    its stream is venue-wide.
    """

    exchange: str
    url: str
    symbol_source: Callable[[], Iterable[str]] | None = None

    def symbols(self) -> tuple[str, ...]:
        if self.symbol_source is None:
            return ()
        return tuple(dict.fromkeys(self.symbol_source()))

    def subscribe_frames(self, symbols: tuple[str, ...]) -> tuple[str, ...]:
        """Frames to send after connecting (Bybit subscribes; Binance does not)."""
        if self.exchange != "bybit" or not symbols:
            return ()
        topics = [f"allLiquidation.{s.replace('-', '')}" for s in symbols]
        return tuple(
            json.dumps({"op": "subscribe", "args": topics[i : i + _BYBIT_SUBSCRIBE_CHUNK]})
            for i in range(0, len(topics), _BYBIT_SUBSCRIBE_CHUNK)
        )

    def parse(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        if self.exchange == "bybit":
            return parse_bybit_all_liquidation(payload, exchange=self.exchange)
        return parse_binance_force_order(payload, exchange=self.exchange)


def bybit_source(
    symbol_source: Callable[[], Iterable[str]],
    *,
    url: str = BYBIT_LINEAR_STREAM_DEFAULT,
) -> LiquidationSource:
    """Bybit linear-perp source subscribing ``allLiquidation`` for the live universe."""
    return LiquidationSource(exchange="bybit", url=url, symbol_source=symbol_source)


def binance_source(*, base_url: str = BINANCE_FSTREAM_DEFAULT) -> LiquidationSource:
    """Binance USDⓈ-M venue-wide source. No subscribe frame, no symbol list."""
    return LiquidationSource(
        exchange="binance",
        url=f"{base_url.rstrip('/')}/ws/{_FORCE_ORDER_STREAM}",
    )


class LiquidationIngester:
    """Streams a venue's liquidation feed into ``market_data.liquidations``."""

    def __init__(
        self,
        *,
        source: LiquidationSource,
        flush_interval_s: float = 5.0,
        max_buffer: int = 5_000,
        reconnect_delay_s: float = 5.0,
        ping_interval_s: float = 20.0,
        ping_timeout_s: float = 20.0,
        silence_alert_s: float = 900.0,
    ) -> None:
        self._source = source
        self._flush_interval_s = flush_interval_s
        self._max_buffer = max_buffer
        self._reconnect_delay_s = reconnect_delay_s
        self._ping_interval_s = ping_interval_s
        self._ping_timeout_s = ping_timeout_s
        self._silence_alert_s = silence_alert_s
        self._buffer: list[dict[str, Any]] = []
        self._stream_task: asyncio.Task[None] | None = None
        self._flush_task: asyncio.Task[None] | None = None
        self._running = False
        self._dropped = 0
        self._frames_seen = 0
        self._last_frame_monotonic: float | None = None
        self._silence_reported = False
        self._ws: Any = None
        self._subscribed: tuple[str, ...] = ()

    async def start(self) -> None:
        if self._running:
            logger.warning("liquidation_ingester_already_running", exchange=self._source.exchange)
            return
        self._running = True
        self._stream_task = asyncio.create_task(self._stream_loop(), name="liquidation-stream")
        self._flush_task = asyncio.create_task(self._flush_loop(), name="liquidation-flush")
        logger.info("liquidation_ingester_started", exchange=self._source.exchange, url=self._source.url)

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for task in (self._stream_task, self._flush_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001 — shutdown swallow
                    pass
        self._stream_task = None
        self._flush_task = None
        # Best-effort drain so a clean shutdown does not discard buffered events.
        await self._flush()
        logger.info("liquidation_ingester_stopped", exchange=self._source.exchange, dropped=self._dropped)

    async def _stream_loop(self) -> None:
        """Connect, subscribe, consume, reconnect forever."""
        clock = get_clock()
        try:
            while self._running:
                try:
                    async with websockets.connect(
                        self._source.url,
                        ping_interval=self._ping_interval_s,
                        ping_timeout=self._ping_timeout_s,
                    ) as ws:
                        self._ws = ws
                        # Resolve the universe at CONNECT time, not at
                        # construction: the scan universe is refreshed daily and
                        # a subscription frozen at process start would keep
                        # watching yesterday's symbols forever.
                        symbols = self._source.symbols()
                        frames = self._source.subscribe_frames(symbols)
                        for frame in frames:
                            await ws.send(frame)
                        self._subscribed = symbols
                        logger.info(
                            "liquidation_ws_connected",
                            exchange=self._source.exchange,
                            url=self._source.url,
                            symbols=len(symbols),
                            subscribe_frames=len(frames),
                        )
                        # Start the silence clock at connect, not at first frame:
                        # the failure mode guarded against is a socket that opens
                        # and then delivers NOTHING, ever.
                        self._last_frame_monotonic = time.monotonic()
                        self._silence_reported = False
                        async for raw in ws:
                            self._on_message(raw)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — any WS/network fault retries
                    logger.warning(
                        "liquidation_ws_disconnected",
                        exchange=self._source.exchange,
                        error=str(exc),
                        retry_in_s=self._reconnect_delay_s,
                    )
                if self._running:
                    await clock.sleep(self._reconnect_delay_s)
        except asyncio.CancelledError:
            logger.debug("liquidation_stream_cancelled", exchange=self._source.exchange)

    def _on_message(self, raw: str | bytes) -> None:
        """Parse and buffer one frame. Never raises — a bad frame must not kill the stream."""
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            return
        if not isinstance(payload, dict):
            return

        # Count EVERY well-formed frame, including subscribe acks and ones that
        # yield no rows. This is the liveness signal: a connected-but-silent
        # socket is indistinguishable from a quiet market unless we track frames
        # rather than inserted rows.
        self._frames_seen += 1
        self._last_frame_monotonic = time.monotonic()
        self._silence_reported = False

        for params in self._source.parse(payload):
            if len(self._buffer) >= self._max_buffer:
                # Shedding the newest keeps the flush bounded during a cascade.
                # The count is logged so an operator can see the feed saturated —
                # silently losing rows would look identical to a quiet market.
                self._dropped += 1
                return
            self._buffer.append(params)

    async def _flush_loop(self) -> None:
        clock = get_clock()
        try:
            while self._running:
                await clock.sleep(self._flush_interval_s)
                await self._flush()
                self._check_silence()
                await self._resubscribe_if_universe_changed()
        except asyncio.CancelledError:
            logger.debug("liquidation_flush_cancelled", exchange=self._source.exchange)
        except Exception:
            logger.exception("liquidation_flush_loop_error", exchange=self._source.exchange)

    async def _resubscribe_if_universe_changed(self) -> None:
        """Close the socket when the scan universe has moved on.

        Bybit has no "replace my subscriptions" verb, and tracking incremental
        subscribe/unsubscribe would mean keeping a second copy of the universe
        in sync with the ingester's. Dropping the connection is cheap (the
        stream loop reconnects on its own delay) and makes the subscribe list a
        pure function of the universe at connect time — one source of truth.
        """
        if self._source.symbol_source is None or self._ws is None:
            return
        current = self._source.symbols()
        if not current or current == self._subscribed:
            return
        logger.info(
            "liquidation_universe_changed",
            exchange=self._source.exchange,
            was=len(self._subscribed),
            now=len(current),
        )
        try:
            await self._ws.close()
        except Exception:  # noqa: BLE001 — the stream loop handles the reconnect
            pass

    def _check_silence(self) -> None:
        """Escalate a connected-but-silent socket from invisible to loud.

        Binance's futures WS edge can complete the upgrade handshake and then
        never deliver a frame — observed 2026-08-07 on the production node,
        where Binance spot WS and Bybit WS worked fine from the same host. The
        socket stays OPEN, so no reconnect fires, no exception is raised, and
        the ingester looks healthy while writing nothing. That is the
        silent-staleness trap this platform has been bitten by before (the dead
        ``lob_snapshots`` feed has the same signature).

        Note this watches *frames*, not rows: on Bybit a quiet market legitimately
        produces no liquidations for a long stretch, but the socket still carries
        heartbeats and acks. Zero frames for the whole window is a broken feed.
        """
        if self._last_frame_monotonic is None:
            return
        idle_s = time.monotonic() - self._last_frame_monotonic
        if idle_s < self._silence_alert_s or self._silence_reported:
            return
        self._silence_reported = True
        logger.error(
            "liquidation_stream_silent",
            exchange=self._source.exchange,
            idle_s=round(idle_s, 1),
            frames_seen=self._frames_seen,
            url=self._source.url,
            hint="socket open but no frames — suspect a blocked/degraded WS edge, not a quiet market",
        )

    async def _flush(self) -> int:
        """Write the buffer in one transaction. Returns rows attempted."""
        if not self._buffer:
            return 0
        batch, self._buffer = self._buffer, []
        try:
            async with get_session() as session:
                await session.execute(_INSERT_SQL, batch)
                await session.commit()
        except Exception:
            logger.exception("liquidation_persist_error", exchange=self._source.exchange, rows=len(batch))
            return 0
        logger.info(
            "liquidations_persisted",
            exchange=self._source.exchange,
            rows=len(batch),
            dropped=self._dropped,
        )
        return len(batch)
