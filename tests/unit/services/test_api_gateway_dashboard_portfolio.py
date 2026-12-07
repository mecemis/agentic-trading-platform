"""API gateway ``/api/v1/dashboard/portfolio`` aggregation contract tests.

The portfolio page renders balance KPIs, analytics (exposure by asset and
strategy, concentration), PnL by strategy from positions, capital
allocation and the equity/drawdown history from this one response. Every
part comes from portfolio-state-svc; a failing part yields an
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

PORTFOLIO_PATH = "/api/v1/dashboard/portfolio"
PORTFOLIO_URL = "http://portfolio.test"

BALANCE = {"environment": "paper", "total_equity": 100_000.0, "peak_equity": 101_000.0}
ANALYTICS = {"concentration_hhi": 0.4, "asset_exposures": [], "strategy_exposures": []}
POSITIONS = [{"id": "p1", "strategy_id": "sma", "realized_pnl": 1.0, "unrealized_pnl": 2.0}]
ALLOCATIONS = [{"strategy_id": "sma", "allocated_weight": 0.5, "current_weight": 0.4, "max_weight": 0.6}]
SNAPSHOTS = [{"total_equity": 100_000.0, "snapshot_at": "2026-12-07T12:00:00+00:00"}]

RESPONSES = {
    "/api/v1/portfolio/balance": BALANCE,
    "/api/v1/portfolio/analytics": ANALYTICS,
    "/api/v1/portfolio/positions": POSITIONS,
    "/api/v1/portfolio/allocation": ALLOCATIONS,
    "/api/v1/portfolio/snapshots": SNAPSHOTS,
}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(portfolio_state=PORTFOLIO_URL), http_client)
    return TestClient(app)


def test_portfolio_aggregates_every_part_for_the_environment() -> None:
    # Arrange
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=RESPONSES[request.url.path])

    client = _client(handler)

    # Act
    resp = client.get(PORTFOLIO_PATH, params={"environment": "shadow"})

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "shadow"
    assert body["balance"] == BALANCE
    assert body["analytics"] == ANALYTICS
    assert body["positions"] == POSITIONS
    assert body["allocations"] == ALLOCATIONS
    assert body["snapshots"] == SNAPSHOTS
    assert {u.host for u in seen} == {"portfolio.test"}
    assert all(u.params["environment"] == "shadow" for u in seen)
    snapshot_call = next(u for u in seen if u.path.endswith("/snapshots"))
    assert int(snapshot_call.params["limit"]) > 0


def test_failing_part_is_an_error_slot_not_a_failed_response() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/analytics"):
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json=RESPONSES[request.url.path])

    client = _client(handler)

    # Act
    resp = client.get(PORTFOLIO_PATH)

    # Assert
    assert resp.status_code == 200
    assert "error" in resp.json()["analytics"]
    assert resp.json()["balance"] == BALANCE


def test_environment_is_validated_before_any_downstream_call() -> None:
    # Arrange
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json={})

    client = _client(handler)

    # Act
    resp = client.get(PORTFOLIO_PATH, params={"environment": "paper&limit=1"})

    # Assert
    assert resp.status_code == 422
    assert seen == []
