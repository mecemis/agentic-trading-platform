"""API gateway accounts proxy contract tests.

The gateway forwards ``/api/v1/accounts/{balance,positions}`` to
live-execution-svc's adapter-backed endpoints, propagates the caller's
Authorization header, surfaces downstream status/bodies, and maps transport
failures to 502.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.accounts import init_accounts_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

LIVE_EXEC_URL = "http://live-exec.test"


class _Downstream:
    def __init__(self) -> None:
        self.last_request: httpx.Request | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        path = request.url.path
        if path == "/api/v1/live/balance":
            return httpx.Response(
                200,
                json={
                    "total_equity": "1234.56",
                    "available_balance": "1000.00",
                    "margin_used": "0",
                    "unrealized_pnl": "0",
                },
            )
        if path == "/api/v1/live/positions":
            if request.url.host == "boom.test":  # unreachable-path trigger
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTC-USDT",
                        "side": "long",
                        "quantity": "0.01",
                        "avg_entry_price": "0",
                        "unrealized_pnl": "0",
                    }
                ],
            )
        if path == "/api/v1/live/venue":
            return httpx.Response(
                200,
                json={
                    "exchange": "binance",
                    "market_type": "futures",
                    "network": "testnet",
                    "real_money": False,
                },
            )
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def downstream() -> _Downstream:
    return _Downstream()


@pytest.fixture()
def client(downstream: _Downstream) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_accounts_routes(ServiceURLs(live_execution=LIVE_EXEC_URL), http_client)
    return TestClient(app)


def test_balance_proxied(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get("/api/v1/accounts/balance")
    assert resp.status_code == 200
    assert resp.json()["total_equity"] == "1234.56"
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "live-exec.test"


def test_positions_proxied(client: TestClient) -> None:
    resp = client.get("/api/v1/accounts/positions")
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, list)
    assert body[0]["symbol"] == "BTC-USDT"


def test_venue_proxied(client: TestClient, downstream: _Downstream) -> None:
    """Without this the balance above has no account identity at all."""
    resp = client.get("/api/v1/accounts/venue")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "exchange": "binance",
        "market_type": "futures",
        "network": "testnet",
        "real_money": False,
    }
    assert downstream.last_request is not None
    assert downstream.last_request.url.path == "/api/v1/live/venue"


def test_authorization_header_is_forwarded(client: TestClient, downstream: _Downstream) -> None:
    client.get("/api/v1/accounts/balance", headers={"Authorization": "Bearer tok-123"})
    assert downstream.last_request is not None
    assert downstream.last_request.headers.get("authorization") == "Bearer tok-123"


def test_downstream_unreachable_maps_to_502(downstream: _Downstream) -> None:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_accounts_routes(ServiceURLs(live_execution="http://boom.test"), http_client)
    resp = TestClient(app).get("/api/v1/accounts/positions")
    assert resp.status_code == 502
