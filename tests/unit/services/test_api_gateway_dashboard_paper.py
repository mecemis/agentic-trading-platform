"""API gateway ``/api/v1/dashboard/paper`` aggregation contract tests.

The Paper Monitor page shows the paper book's open positions (from
portfolio-state-svc) and the simulated order history (from
paper-execution-svc) from this one response. A failing part yields an
``{"error": ...}`` object in its slot instead of failing the response.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

PAPER_PATH = "/api/v1/dashboard/paper"
PORTFOLIO_URL = "http://portfolio.test"
PAPER_URL = "http://paper.test"

POSITIONS = [{"id": "p1", "symbol": "BTC-USDT", "side": "long", "quantity": 0.1}]
ORDERS = {"orders": [{"id": 1, "order_id": "o1", "status": "filled"}], "total": 1, "limit": 100, "offset": 0}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(portfolio_state=PORTFOLIO_URL, paper_execution=PAPER_URL), http_client)
    return TestClient(app)


def _serve(seen: list[httpx.URL]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if request.url.host == "portfolio.test" and request.url.path == "/api/v1/portfolio/positions":
            return httpx.Response(200, json=POSITIONS)
        if request.url.host == "paper.test" and request.url.path == "/api/v1/paper/orders":
            return httpx.Response(200, json=ORDERS)
        return httpx.Response(404, json={"detail": "unexpected"})

    return handler


def test_paper_combines_positions_and_orders() -> None:
    # Arrange
    seen: list[httpx.URL] = []
    client = _client(_serve(seen))

    # Act
    resp = client.get(PAPER_PATH)

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "paper"
    assert body["positions"] == POSITIONS
    assert body["orders"] == ORDERS
    positions_call = next(u for u in seen if u.host == "portfolio.test")
    assert positions_call.params["environment"] == "paper"


def test_order_limit_is_forwarded_and_bounded() -> None:
    # Arrange
    seen: list[httpx.URL] = []
    client = _client(_serve(seen))

    # Act
    ok = client.get(PAPER_PATH, params={"limit": 25})
    too_big = client.get(PAPER_PATH, params={"limit": 10_000})

    # Assert
    assert ok.status_code == 200
    orders_call = next(u for u in seen if u.host == "paper.test")
    assert orders_call.params["limit"] == "25"
    assert too_big.status_code == 422


def test_failing_part_is_an_error_slot_not_a_failed_response() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "paper.test":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json=POSITIONS)

    client = _client(handler)

    # Act
    resp = client.get(PAPER_PATH)

    # Assert
    assert resp.status_code == 200
    assert "error" in resp.json()["orders"]
    assert resp.json()["positions"] == POSITIONS
