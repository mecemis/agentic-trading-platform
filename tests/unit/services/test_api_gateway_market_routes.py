"""API gateway market-data proxy contract tests.

The gateway must forward chart queries to market-data-svc verbatim,
propagate downstream status codes/bodies (unlike the aggregate views
that use ``_safe_get``'s 200-with-error-dict convention), and map
transport failures to 502.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA_URL = "http://market-data.test"
LIVE_EXECUTION_URL = "http://live-exec.test"
PAPER_EXECUTION_URL = "http://paper-exec.test"
PORTFOLIO_STATE_URL = "http://portfolio-state.test"
AUDIT_URL = "http://audit.test"

_REJECTED_INTENT = {
    "verdict": "rejected",
    "created_at": "2026-07-01T11:00:00+00:00",
    "intent_id": "intent-r1",
    "symbol": "BTC-USDT",
    "direction": "long",
    "strategy_id": "example-momentum-v1",
    "quantity": None,
    "reason": "Risk engine rejected: max_exposure",
}

_OPEN_POSITION = {
    "id": "pos-1",
    "environment": "live",
    "symbol": "BTC-USDT",
    "strategy_id": "tsmom-btc-v1-mop-v1",
    "side": "short",
    "quantity": 0.0083,
    "avg_entry_price": 59694.9,
    "current_price": 61159.6,
    "unrealized_pnl": -12.95381,
    "realized_pnl": 0.0,
    "position_type": "directional",
    "opened_at": "2026-05-27T05:05:42.453401+00:00",
    "updated_at": "2026-07-02T11:00:00+00:00",
}

_FLAT_POSITION = {
    **_OPEN_POSITION,
    "id": "pos-2",
    "strategy_id": "example-momentum-v1",
    "side": "flat",
    "quantity": 0.0,
    "unrealized_pnl": 0.0,
}

_LIVE_ORDER = {
    "order_id": "live-intent-1",
    "intent_id": "intent-1",
    "symbol": "BTC-USDT",
    "side": "buy",
    "order_type": "market",
    "quantity": "0.5",
    "price": None,
    "filled_quantity": "0.5",
    "avg_fill_price": "60000.5",
    "status": "filled",
    "strategy_id": "example-momentum-v1",
    "submitted_at": "2026-07-01T12:00:00+00:00",
    "last_updated_at": "2026-07-01T12:00:01+00:00",
}

_PAPER_ORDER = {
    "order_id": "paper-1",
    "intent_id": "intent-2",
    "symbol": "BTC-USDT",
    "side": "sell",
    "order_type": "market",
    "quantity": "1.0",
    "price": "50000.0",
    "filled_quantity": "1.0",
    "avg_fill_price": "50001.5",
    "status": "filled",
    "strategy_id": "tsmom-btc-v1",
    "created_at": "2026-05-01T09:30:00+00:00",
    "updated_at": "2026-05-01T09:30:01+00:00",
}


class _Downstream:
    """Mock downstream services; records the last proxied request."""

    def __init__(self) -> None:
        self.last_request: httpx.Request | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        if request.url.path == "/api/v1/candles":
            if request.url.params.get("interval") == "3m":
                return httpx.Response(422, json={"detail": "unsupported interval '3m'"})
            if request.url.params.get("symbol") == "BOOM":
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(200, json={"symbol": request.url.params.get("symbol"), "candles": []})
        if request.url.path == "/api/v1/candles/meta":
            return httpx.Response(200, json={"series": [], "cached": False})
        if request.url.path == "/api/v1/levels":
            return httpx.Response(
                200,
                json={"symbol": request.url.params.get("symbol"), "levels": [], "zones": [], "pivots": None},
            )
        if request.url.host == "live-exec.test" and request.url.path == "/api/v1/live/orders/history":
            return httpx.Response(200, json={"orders": [_LIVE_ORDER], "count": 1})
        if request.url.host == "paper-exec.test" and request.url.path == "/api/v1/paper/orders":
            return httpx.Response(200, json={"orders": [_PAPER_ORDER], "total": 1, "limit": 500, "offset": 0})
        if request.url.host == "portfolio-state.test" and request.url.path == "/api/v1/portfolio/positions":
            return httpx.Response(200, json=[_OPEN_POSITION, _FLAT_POSITION])
        if request.url.host == "audit.test" and request.url.path == "/api/v1/audit/intents":
            return httpx.Response(200, json={"intents": [_REJECTED_INTENT], "count": 1})
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def downstream() -> _Downstream:
    return _Downstream()


@pytest.fixture()
def client(downstream: _Downstream) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_query_routes(
        ServiceURLs(
            market_data=MARKET_DATA_URL,
            live_execution=LIVE_EXECUTION_URL,
            paper_execution=PAPER_EXECUTION_URL,
            portfolio_state=PORTFOLIO_STATE_URL,
            audit=AUDIT_URL,
        ),
        http_client,
    )
    return TestClient(app)


def test_market_candles_forwards_params(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get(
        "/api/v1/market/candles",
        params={
            "symbol": "BTC-USDT",
            "exchange": "binance",
            "interval": "5m",
            "from": "2026-01-01T00:00:00Z",
            "to": "2026-02-01T00:00:00Z",
            "limit": "600",
        },
    )

    assert resp.status_code == 200
    assert resp.json()["symbol"] == "BTC-USDT"
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "market-data.test"
    params = downstream.last_request.url.params
    assert params.get("symbol") == "BTC-USDT"
    assert params.get("interval") == "5m"
    assert params.get("from") == "2026-01-01T00:00:00Z"
    assert params.get("to") == "2026-02-01T00:00:00Z"
    assert params.get("limit") == "600"


def test_market_candles_omits_unset_optionals(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get("/api/v1/market/candles", params={"symbol": "ETH-USDT"})

    assert resp.status_code == 200
    assert downstream.last_request is not None
    params = downstream.last_request.url.params
    assert "from" not in params
    assert "to" not in params


def test_market_candles_propagates_downstream_422(client: TestClient) -> None:
    resp = client.get("/api/v1/market/candles", params={"symbol": "BTC-USDT", "interval": "3m"})

    assert resp.status_code == 422
    assert "interval" in resp.json()["detail"]


def test_market_candles_maps_transport_failure_to_502(client: TestClient) -> None:
    resp = client.get("/api/v1/market/candles", params={"symbol": "BOOM"})

    assert resp.status_code == 502
    assert "detail" in resp.json()


def test_market_levels_forwards_params(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get(
        "/api/v1/market/levels",
        params={"symbol": "BTC-USDT", "exchange": "binance", "interval": "1h", "lookback": "500"},
    )

    assert resp.status_code == 200
    assert resp.json()["symbol"] == "BTC-USDT"
    assert downstream.last_request is not None
    assert downstream.last_request.url.path == "/api/v1/levels"
    params = downstream.last_request.url.params
    assert params.get("interval") == "1h"
    assert params.get("lookback") == "500"


def test_market_levels_omits_unset_lookback(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get("/api/v1/market/levels", params={"symbol": "ETH-USDT"})

    assert resp.status_code == 200
    assert downstream.last_request is not None
    assert "lookback" not in downstream.last_request.url.params


def test_market_meta_proxies(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get("/api/v1/market/meta")

    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    assert body == {"series": [], "cached": False}
    assert downstream.last_request is not None
    assert downstream.last_request.url.path == "/api/v1/candles/meta"


def test_market_candles_response_is_json(client: TestClient) -> None:
    resp = client.get("/api/v1/market/candles", params={"symbol": "BTC-USDT"})
    # Body must round-trip as JSON for the dashboard fetch client.
    json.loads(resp.content)


# ---------------------------------------------------------------------------
# Signal overlays — /api/v1/market/signals
# ---------------------------------------------------------------------------


def test_market_signals_live_normalized(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get(
        "/api/v1/market/signals",
        params={
            "symbol": "BTC-USDT",
            "environment": "live",
            "from": "2026-07-01T00:00:00Z",
            "limit": "100",
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "live"
    assert body["symbol"] == "BTC-USDT"
    assert body["count"] == 1
    sig = body["signals"][0]
    assert sig == {
        "t": 1782907200,  # 2026-07-01T12:00:00Z
        "side": "buy",
        "status": "filled",
        "price": 60000.5,
        "quantity": 0.5,
        "strategy_id": "example-momentum-v1",
        "order_id": "live-intent-1",
    }
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "live-exec.test"
    params = downstream.last_request.url.params
    assert params.get("symbol") == "BTC-USDT"
    assert params.get("from") == "2026-07-01T00:00:00Z"
    assert params.get("limit") == "100"


def test_market_signals_paper_normalized(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get(
        "/api/v1/market/signals",
        params={"symbol": "BTC-USDT", "environment": "paper"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "paper"
    sig = body["signals"][0]
    assert sig["t"] == 1777627800  # 2026-05-01T09:30:00Z
    assert sig["side"] == "sell"
    assert sig["price"] == 50001.5
    assert sig["quantity"] == 1.0
    assert sig["strategy_id"] == "tsmom-btc-v1"
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "paper-exec.test"


def test_market_signals_rejects_unknown_environment(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/market/signals",
        params={"symbol": "BTC-USDT", "environment": "backtest"},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Position overlays — /api/v1/market/positions
# ---------------------------------------------------------------------------


def test_market_positions_returns_open_positions_only(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get(
        "/api/v1/market/positions",
        params={"symbol": "BTC-USDT", "environment": "live"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "live"
    assert body["symbol"] == "BTC-USDT"
    assert body["count"] == 1  # the flat row is filtered out
    pos = body["positions"][0]
    assert pos == {
        "strategy_id": "tsmom-btc-v1-mop-v1",
        "side": "short",
        "quantity": 0.0083,
        "avg_entry_price": 59694.9,
        "current_price": 61159.6,
        "unrealized_pnl": -12.95381,
        "opened_at": 1779858342,  # 2026-05-27T05:05:42Z
    }
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "portfolio-state.test"
    params = downstream.last_request.url.params
    assert params.get("environment") == "live"
    assert params.get("symbol") == "BTC-USDT"


def test_market_positions_rejects_unknown_environment(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/market/positions",
        params={"symbol": "BTC-USDT", "environment": "shadow"},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Intent overlays — /api/v1/market/intents
# ---------------------------------------------------------------------------


def test_market_intents_normalized(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get(
        "/api/v1/market/intents",
        params={
            "symbol": "BTC-USDT",
            "environment": "live",
            "verdict": "rejected",
            "from": "2026-07-01T00:00:00Z",
            "limit": "100",
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "live"
    assert body["symbol"] == "BTC-USDT"
    assert body["count"] == 1
    intent = body["intents"][0]
    assert intent == {
        "t": 1782903600,  # 2026-07-01T11:00:00Z
        "verdict": "rejected",
        "direction": "long",
        "strategy_id": "example-momentum-v1",
        "quantity": None,
        "reason": "Risk engine rejected: max_exposure",
        "intent_id": "intent-r1",
    }
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "audit.test"
    params = downstream.last_request.url.params
    assert params.get("symbol") == "BTC-USDT"
    assert params.get("environment") == "live"
    assert params.get("verdict") == "rejected"
    assert params.get("from") == "2026-07-01T00:00:00Z"
    assert params.get("limit") == "100"


def test_market_intents_rejects_unknown_environment(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/market/intents",
        params={"symbol": "BTC-USDT", "environment": "backtest"},
    )
    assert resp.status_code == 422
