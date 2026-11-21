"""Live candle WebSocket fan-out (Markets/Charts Phase 2).

market-data-svc publishes ``market.candle.closed.{symbol}.{interval}``
for every *closed* candle it ingests (stored intervals: 1m, 5m, 1h).
The gateway holds one JetStream subscription on the wildcard and fans
each event out to dashboard sockets subscribed to that exact
(exchange, symbol, interval).

Clients connect to ``/ws/candles?exchange=&symbol=&interval=`` — the
subscription is connection-scoped (change selection = reconnect), so
there is no message protocol to version. Frames mirror the REST candle
shape::

    {"type": "candle", "exchange", "symbol", "interval",
     "candle": {"t", "o", "h", "l", "c", "v", "qv", "n"}}

Aggregated chart intervals (15m/4h/1d) are NOT streamed: the frontend
subscribes to the source interval (1m/1h) and rolls the in-progress
bucket client-side with the same boundary math the REST API uses.

Delivery is best-effort: no replay, no acks; a client that misses
events re-seeds over REST on reconnect. Slow consumers are dropped
after a short send timeout so one stalled socket cannot block the
fan-out loop.
"""

from __future__ import annotations

import asyncio
from datetime import UTC
from typing import Any, Protocol

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from platform_events.payloads.market import CandleClosedPayload
from platform_observability import get_logger
from platform_observability.metrics import (
    candle_ws_clients,
    candle_ws_messages_sent_total,
)

logger = get_logger(__name__)

router = APIRouter(tags=["candles-ws"])

_SERVICE = "api-gateway"

#: Intervals that market-data-svc actually ingests and publishes events for.
STREAMABLE_INTERVALS = {"1m", "5m", "1h"}

CANDLE_SUBSCRIBE_SUBJECT = "market.candle.closed.>"
CANDLE_STREAM = "MARKET"
CANDLE_DURABLE = "api-gateway-candle-ws"

#: A socket that cannot take a frame within this window is dropped.
_SEND_TIMEOUT_S = 2.0

#: Close code for invalid subscription parameters (4xxx = application).
WS_CLOSE_BAD_PARAMS = 4400


class _JsonSocket(Protocol):
    """The slice of WebSocket the manager needs (test-stubbable)."""

    async def send_json(self, data: dict[str, Any], /) -> None: ...  # noqa: E704


class CandleStreamManager:
    """Routes candle-closed envelopes to subscribed sockets."""

    def __init__(self) -> None:
        self._subscribers: dict[tuple[str, str, str], set[_JsonSocket]] = {}

    def register(self, socket: _JsonSocket, *, exchange: str, symbol: str, interval: str) -> None:
        key = (exchange, symbol, interval)
        self._subscribers.setdefault(key, set()).add(socket)
        candle_ws_clients.labels(service=_SERVICE).set(self.subscriber_count())

    def unregister(self, socket: _JsonSocket, *, exchange: str, symbol: str, interval: str) -> None:
        key = (exchange, symbol, interval)
        sockets = self._subscribers.get(key)
        if sockets is None:
            return
        sockets.discard(socket)
        if not sockets:
            del self._subscribers[key]
        candle_ws_clients.labels(service=_SERVICE).set(self.subscriber_count())

    def subscriber_count(self) -> int:
        return sum(len(sockets) for sockets in self._subscribers.values())

    async def dispatch(self, envelope: dict[str, Any]) -> int:
        """Fan one NATS envelope out to matching sockets; returns deliveries.

        Never raises on malformed input — a poison message would
        otherwise nak-loop in the JetStream consumer.
        """
        try:
            payload = CandleClosedPayload(**envelope.get("payload", envelope))
        except Exception as exc:  # noqa: BLE001 - malformed producer message
            logger.warning("candle_ws_envelope_invalid", error=str(exc))
            return 0

        key = (payload.exchange, payload.symbol, payload.interval)
        sockets = self._subscribers.get(key)
        if not sockets:
            return 0

        message = {
            "type": "candle",
            "exchange": payload.exchange,
            "symbol": payload.symbol,
            "interval": payload.interval,
            "candle": {
                "t": int(payload.open_time.astimezone(UTC).timestamp()),
                "o": float(payload.open),
                "h": float(payload.high),
                "l": float(payload.low),
                "c": float(payload.close),
                "v": float(payload.volume),
                "qv": float(payload.quote_volume),
                "n": payload.trade_count,
            },
        }

        delivered = 0
        for socket in list(sockets):
            try:
                await asyncio.wait_for(socket.send_json(message), timeout=_SEND_TIMEOUT_S)
                delivered += 1
            except Exception:  # noqa: BLE001 - closed/stalled socket
                self.unregister(socket, exchange=key[0], symbol=key[1], interval=key[2])

        if delivered:
            candle_ws_messages_sent_total.labels(service=_SERVICE).inc(delivered)
        return delivered


manager = CandleStreamManager()


async def start_candle_stream(nats_bus: Any) -> None:
    """Attach the fan-out to NATS. Called once from the gateway lifespan."""
    await nats_bus.subscribe(
        subject=CANDLE_SUBSCRIBE_SUBJECT,
        durable=CANDLE_DURABLE,
        handler=manager.dispatch,
        stream=CANDLE_STREAM,
        deliver_policy="new",
    )
    logger.info("candle_ws_stream_started", subject=CANDLE_SUBSCRIBE_SUBJECT, durable=CANDLE_DURABLE)


@router.websocket("/ws/candles")
async def candle_stream(websocket: WebSocket) -> None:
    """Connection-scoped live candle subscription."""
    params = websocket.query_params
    exchange = params.get("exchange", "binance").strip()
    symbol = params.get("symbol", "").strip()
    interval = params.get("interval", "1m").strip()

    await websocket.accept()

    if not symbol or not exchange or interval not in STREAMABLE_INTERVALS:
        streamable = ", ".join(sorted(STREAMABLE_INTERVALS))
        await websocket.close(
            code=WS_CLOSE_BAD_PARAMS,
            reason=f"symbol required; interval must be one of: {streamable}",
        )
        return

    manager.register(websocket, exchange=exchange, symbol=symbol, interval=interval)
    logger.info("candle_ws_subscribed", exchange=exchange, symbol=symbol, interval=interval)
    try:
        # Server-push only; we drain (and ignore) client frames to keep
        # the connection alive and detect disconnects promptly.
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        manager.unregister(websocket, exchange=exchange, symbol=symbol, interval=interval)
        logger.info("candle_ws_unsubscribed", exchange=exchange, symbol=symbol, interval=interval)
