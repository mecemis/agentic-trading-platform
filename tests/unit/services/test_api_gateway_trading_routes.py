"""API gateway manual-trading proxy contract tests.

The gateway forwards ``/api/v1/trading/manual-order`` to position-sizing-agent,
propagates the caller's Authorization header + body, surfaces downstream
status/bodies, and maps transport failures to 502.
"""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.trading import init_trading_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

SIZING_URL = "http://sizing.test"


class _Downstream:
    def __init__(self) -> None:
        self.last_request: httpx.Request | None = None
        self.last_body: dict | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        if request.url.host == "boom.test":
            raise httpx.ConnectError("connection refused", request=request)
        self.last_body = json.loads(request.content or b"{}")
        if self.last_body.get("environment") == "live" and not self.last_body.get("confirm"):
            return httpx.Response(400, json={"detail": "live manual orders require confirm=true"})
        return httpx.Response(200, json={"verdict": "approved", "intent_id": "manual-1", "symbol": "BTCUSDT"})


@pytest.fixture()
def downstream() -> _Downstream:
    return _Downstream()


@pytest.fixture()
def client(downstream: _Downstream) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_trading_routes(ServiceURLs(position_sizing=SIZING_URL), http_client)
    return TestClient(app)


def _order(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "environment": "paper",
        "symbol": "BTCUSDT",
        "side": "buy",
        "quantity": "0.01",
        "reference_price": "50000",
    }
    base.update(overrides)
    return base


def test_manual_order_proxied(client: TestClient, downstream: _Downstream) -> None:
    resp = client.post("/api/v1/trading/manual-order", json=_order())
    assert resp.status_code == 200
    assert resp.json()["verdict"] == "approved"
    assert downstream.last_request is not None
    assert downstream.last_request.url.path == "/api/v1/manual/order"
    assert downstream.last_body == _order()


def test_authorization_header_forwarded(client: TestClient, downstream: _Downstream) -> None:
    client.post("/api/v1/trading/manual-order", json=_order(), headers={"Authorization": "Bearer t"})
    assert downstream.last_request is not None
    assert downstream.last_request.headers.get("authorization") == "Bearer t"


def test_downstream_400_is_surfaced(client: TestClient) -> None:
    resp = client.post("/api/v1/trading/manual-order", json=_order(environment="live"))
    assert resp.status_code == 400
    assert "confirm" in resp.json()["detail"]


def test_downstream_unreachable_maps_to_502(downstream: _Downstream) -> None:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_trading_routes(ServiceURLs(position_sizing="http://boom.test"), http_client)
    resp = TestClient(app).post("/api/v1/trading/manual-order", json=_order())
    assert resp.status_code == 502
