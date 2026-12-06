"""API gateway ``/api/v1/dashboard/overview`` aggregation contract tests.

The overview page renders KPIs, open positions and the equity curve from
this one response, so it carries the portfolio balance, positions, risk
state, approved strategies and recent portfolio snapshots. A failing
downstream yields an ``{"error": ...}`` object in its slot instead of
failing the whole response.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

OVERVIEW_PATH = "/api/v1/dashboard/overview"
PORTFOLIO_URL = "http://portfolio.test"
SNAPSHOT = {"total_equity": 100_000.0, "snapshot_at": "2026-12-06T12:00:00+00:00"}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(portfolio_state=PORTFOLIO_URL), http_client)
    return TestClient(app)


def test_overview_includes_recent_portfolio_snapshots() -> None:
    # Arrange
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if request.url.path.endswith("/snapshots"):
            return httpx.Response(200, json=[SNAPSHOT])
        return httpx.Response(200, json=[] if request.url.path.endswith(("/positions", "/approved")) else {})

    client = _client(handler)

    # Act
    body = client.get(OVERVIEW_PATH, params={"environment": "paper"}).json()

    # Assert
    assert body["snapshots"] == [SNAPSHOT]
    snapshot_calls = [u for u in seen if u.path.endswith("/snapshots")]
    assert len(snapshot_calls) == 1
    assert snapshot_calls[0].host == "portfolio.test"
    assert snapshot_calls[0].params["environment"] == "paper"
    assert int(snapshot_calls[0].params["limit"]) > 0


def test_failing_snapshot_source_is_an_error_slot_not_a_failed_response() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/snapshots"):
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={})

    client = _client(handler)

    # Act
    resp = client.get(OVERVIEW_PATH)

    # Assert
    assert resp.status_code == 200
    assert "error" in resp.json()["snapshots"]
    assert "portfolio" in resp.json()
