"""Tests for the api-gateway live candle WebSocket fan-out.

The dispatch path is tested with fake sockets against a realistic NATS
envelope (Decimals serialized as strings, datetimes via ``str()`` — the
``json.dumps(default=str)`` wire shape). The route is tested through
TestClient for subscription registration, parameter validation, and
clean disconnect.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from api_gateway.main import create_app
from api_gateway.ws_candles import STREAMABLE_INTERVALS, CandleStreamManager, manager
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

pytestmark = pytest.mark.unit


def _envelope(
    *,
    symbol: str = "BTC-USDT",
    interval: str = "1m",
    exchange: str = "binance",
) -> dict[str, Any]:
    # Mirrors NATSBus.publish_event: model_dump() + json.dumps(default=str),
    # so Decimals and datetimes arrive as strings (str(), not isoformat()).
    return {
        "event_id": "0197-test",
        "event_type": "market.candle.closed",
        "timestamp": "2026-07-02 06:31:00.123456+00:00",
        "source": "market-data-svc",
        "schema_version": "1.0.0",
        "trace_id": "trace-1",
        "payload": {
            "symbol": symbol,
            "interval": interval,
            "exchange": exchange,
            "open": "60480.0",
            "high": "60498.9",
            "low": "60404.8",
            "close": "60425.7",
            "volume": "596.94",
            "quote_volume": "36089249.5654",
            "trade_count": 13343,
            "open_time": "2026-07-02 06:30:00+00:00",
            "close_time": "2026-07-02 06:30:59.999000+00:00",
        },
    }


class _FakeSocket:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self._fail = fail

    async def send_json(self, data: dict[str, Any]) -> None:
        if self._fail:
            raise RuntimeError("socket closed")
        self.sent.append(data)


def test_dispatch_delivers_compact_candle_to_matching_subscriber() -> None:
    mgr = CandleStreamManager()
    sock = _FakeSocket()
    mgr.register(sock, exchange="binance", symbol="BTC-USDT", interval="1m")

    delivered = asyncio.run(mgr.dispatch(_envelope()))

    assert delivered == 1
    assert len(sock.sent) == 1
    msg = sock.sent[0]
    assert msg["type"] == "candle"
    assert msg["exchange"] == "binance"
    assert msg["symbol"] == "BTC-USDT"
    assert msg["interval"] == "1m"
    candle = msg["candle"]
    assert candle["t"] == 1782973800  # 2026-07-02T06:30:00Z
    assert candle["o"] == 60480.0
    assert candle["c"] == 60425.7
    assert candle["v"] == 596.94
    assert candle["n"] == 13343


def test_dispatch_skips_non_matching_subscriptions() -> None:
    mgr = CandleStreamManager()
    other_symbol = _FakeSocket()
    other_interval = _FakeSocket()
    other_exchange = _FakeSocket()
    mgr.register(other_symbol, exchange="binance", symbol="ETH-USDT", interval="1m")
    mgr.register(other_interval, exchange="binance", symbol="BTC-USDT", interval="5m")
    mgr.register(other_exchange, exchange="binance_spot", symbol="BTC-USDT", interval="1m")

    delivered = asyncio.run(mgr.dispatch(_envelope()))

    assert delivered == 0
    assert other_symbol.sent == []
    assert other_interval.sent == []
    assert other_exchange.sent == []


def test_dispatch_prunes_dead_sockets() -> None:
    mgr = CandleStreamManager()
    dead = _FakeSocket(fail=True)
    alive = _FakeSocket()
    mgr.register(dead, exchange="binance", symbol="BTC-USDT", interval="1m")
    mgr.register(alive, exchange="binance", symbol="BTC-USDT", interval="1m")

    delivered = asyncio.run(mgr.dispatch(_envelope()))

    assert delivered == 1
    assert alive.sent and not dead.sent
    assert mgr.subscriber_count() == 1  # dead socket dropped

    # A second dispatch must not attempt the dead socket again.
    delivered_again = asyncio.run(mgr.dispatch(_envelope()))
    assert delivered_again == 1


def test_dispatch_tolerates_malformed_envelope() -> None:
    mgr = CandleStreamManager()
    sock = _FakeSocket()
    mgr.register(sock, exchange="binance", symbol="BTC-USDT", interval="1m")

    # Must not raise — a poison message would otherwise nak-loop in NATS.
    assert asyncio.run(mgr.dispatch({"payload": {"symbol": "BTC-USDT"}})) == 0
    assert asyncio.run(mgr.dispatch({"garbage": True})) == 0
    assert sock.sent == []


def test_unregister_unknown_socket_is_noop() -> None:
    mgr = CandleStreamManager()
    mgr.unregister(_FakeSocket(), exchange="binance", symbol="BTC-USDT", interval="1m")
    assert mgr.subscriber_count() == 0


def test_streamable_intervals_are_the_stored_live_ones() -> None:
    assert {"1m", "5m", "1h"} == STREAMABLE_INTERVALS


# ---------------------------------------------------------------------------
# WebSocket route
# ---------------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def test_ws_route_registers_and_unregisters(client: TestClient) -> None:
    before = manager.subscriber_count()
    with client.websocket_connect("/ws/candles?symbol=BTC-USDT&exchange=binance&interval=1m"):
        assert manager.subscriber_count() == before + 1
    assert manager.subscriber_count() == before


def test_ws_route_rejects_unknown_interval(client: TestClient) -> None:
    with client.websocket_connect("/ws/candles?symbol=BTC-USDT&interval=4h") as ws:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
    assert exc_info.value.code == 4400


def test_ws_route_rejects_missing_symbol(client: TestClient) -> None:
    with client.websocket_connect("/ws/candles?interval=1m") as ws:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
    assert exc_info.value.code == 4400
