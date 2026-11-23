"""API gateway watchlist proxy contract tests.

The gateway must forward watchlist calls to market-data-svc verbatim,
preserve the 201-created / 200-idempotent distinction, propagate
downstream error details, and map transport failures to 502/504.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.watchlist import init_watchlist_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA_URL = "http://market-data.test"

_ENTRY = {
    "entry_id": "8e2a2b1e-1111-2222-3333-444455556666",
    "owner": "operator",
    "symbol": "BTC-USDT",
    "exchange": "binance",
    "added_at": "2026-07-07T12:00:00+00:00",
    "entry_price": 100000.0,
    "entry_price_source": "candle_1m",
    "last_price": 105000.0,
    "last_price_at": "2026-07-07T13:00:00+00:00",
    "current_change_pct": 5.0,
    "highest_price_since_added": 110000.0,
    "lowest_price_since_added": 99000.0,
    "max_gain_pct": 10.0,
    "max_drawdown_pct": -1.0,
    "updated_at": "2026-07-07T13:00:00+00:00",
}


class _Downstream:
    """Mock market-data-svc; records the last proxied request."""

    def __init__(self) -> None:
        self.last_request: httpx.Request | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        path = request.url.path
        if path == "/api/v1/watchlist" and request.method == "POST":
            body = json.loads(request.content)
            if body["symbol"] == "BOOM-USDT":
                raise httpx.ConnectError("connection refused", request=request)
            if body["symbol"] == "BTCUSDT":
                return httpx.Response(422, json={"detail": "invalid symbol 'BTCUSDT'"})
            if body["symbol"] == "NOPE-USDT":
                return httpx.Response(404, json={"detail": "no 1m price data for NOPE-USDT"})
            if body["symbol"] == "DUP-USDT":
                return httpx.Response(200, json={"created": False, "entry": _ENTRY})
            return httpx.Response(201, json={"created": True, "entry": _ENTRY})
        if path == "/api/v1/watchlist" and request.method == "GET":
            return httpx.Response(200, json={"count": 1, "owner": "operator", "entries": [_ENTRY]})
        if path.endswith("/refresh") and request.method == "POST":
            return httpx.Response(200, json={"entry": _ENTRY})
        if path.startswith("/api/v1/watchlist/") and request.method == "DELETE":
            if "dead" in path:
                return httpx.Response(404, json={"detail": "watchlist entry not found"})
            return httpx.Response(204)
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def downstream() -> _Downstream:
    return _Downstream()


@pytest.fixture()
def client(downstream: _Downstream) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_watchlist_routes(ServiceURLs(market_data=MARKET_DATA_URL), http_client)
    return TestClient(app)


def test_add_forwards_body_and_returns_201(client: TestClient, downstream: _Downstream) -> None:
    resp = client.post("/api/v1/watchlist", json={"symbol": "BTC-USDT"})

    assert resp.status_code == 201
    assert resp.json()["created"] is True
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "market-data.test"
    forwarded: dict[str, Any] = json.loads(downstream.last_request.content)
    # `note` is optional and rides along as None when unset — the proxy declares
    # every field by name, so an absent one is forwarded explicitly rather than
    # dropped. Asserted in full so a field silently VANISHING still fails here.
    assert forwarded == {"symbol": "BTC-USDT", "exchange": "binance", "owner": "operator", "note": None}


def test_add_preserves_idempotent_200(client: TestClient) -> None:
    resp = client.post("/api/v1/watchlist", json={"symbol": "DUP-USDT"})

    assert resp.status_code == 200
    assert resp.json()["created"] is False


def test_add_propagates_downstream_422(client: TestClient) -> None:
    resp = client.post("/api/v1/watchlist", json={"symbol": "BTCUSDT"})

    assert resp.status_code == 422
    assert "invalid symbol" in resp.json()["detail"]


def test_add_propagates_downstream_404(client: TestClient) -> None:
    resp = client.post("/api/v1/watchlist", json={"symbol": "NOPE-USDT"})

    assert resp.status_code == 404


def test_add_maps_transport_failure_to_502(client: TestClient) -> None:
    resp = client.post("/api/v1/watchlist", json={"symbol": "BOOM-USDT"})

    assert resp.status_code == 502


def test_list_forwards_owner_and_refresh(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get("/api/v1/watchlist", params={"owner": "operator", "refresh": "false"})

    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    assert downstream.last_request is not None
    params = downstream.last_request.url.params
    assert params.get("owner") == "operator"
    assert params.get("refresh") == "false"


def test_refresh_proxies(client: TestClient) -> None:
    resp = client.post(f"/api/v1/watchlist/{_ENTRY['entry_id']}/refresh")

    assert resp.status_code == 200
    assert resp.json()["entry"]["symbol"] == "BTC-USDT"


def test_delete_returns_204(client: TestClient) -> None:
    resp = client.delete(f"/api/v1/watchlist/{_ENTRY['entry_id']}")

    assert resp.status_code == 204


def test_delete_propagates_404(client: TestClient) -> None:
    resp = client.delete("/api/v1/watchlist/dead-entry")

    assert resp.status_code == 404
