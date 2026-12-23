"""API gateway ``/api/v1/dashboard/strategies`` aggregation contract tests.

The strategies page renders the strategy registry (every stage, active or
not) next to each strategy's PnL contribution from portfolio analytics. A
failing part yields an ``{"error": ...}`` object in its slot instead of
failing the response.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

STRATEGIES_PATH = "/api/v1/dashboard/strategies"
REGISTRY_URL = "http://registry.test"
PORTFOLIO_URL = "http://portfolio.test"
PROMOTION_URL = "http://promotion.test"

REGISTRY = {"items": [{"strategy_id": "sma-cross", "current_stage": "sandbox"}], "total": 1, "page": 1, "limit": 200}
ANALYTICS = {"strategy_exposures": [{"strategy_id": "sma-cross", "pnl_contribution": "12.5"}]}

SKIPPED = {"strategy_ids": ["sma-cross"]}

RESPONSES = {
    "/api/v1/strategies/": REGISTRY,
    "/api/v1/portfolio/analytics": ANALYTICS,
    "/api/v1/promotion/strategies/skipped": SKIPPED,
}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(
        ServiceURLs(strategy_registry=REGISTRY_URL, portfolio_state=PORTFOLIO_URL, promotion=PROMOTION_URL),
        http_client,
    )
    return TestClient(app)


def test_strategies_aggregates_registry_and_pnl_contribution() -> None:
    # Arrange
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=RESPONSES[request.url.path])

    client = _client(handler)

    # Act
    resp = client.get(STRATEGIES_PATH, params={"environment": "shadow"})

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "shadow"
    assert body["strategies"] == REGISTRY
    assert body["analytics"] == ANALYTICS
    by_path = {u.path: u for u in seen}
    registry = by_path["/api/v1/strategies/"]
    assert registry.host == "registry.test"
    assert int(registry.params["limit"]) > 0
    assert by_path["/api/v1/portfolio/analytics"].params["environment"] == "shadow"


def test_a_failing_part_becomes_an_error_slot() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "portfolio.test":
            return httpx.Response(503, json={"detail": "down"})
        return httpx.Response(200, json=RESPONSES[request.url.path])

    client = _client(handler)

    # Act
    resp = client.get(STRATEGIES_PATH)

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["strategies"] == REGISTRY
    assert "error" in body["analytics"]


def test_an_unknown_environment_is_rejected_before_any_downstream_call() -> None:
    # Arrange
    calls: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(200, json={})

    client = _client(handler)

    # Act
    resp = client.get(STRATEGIES_PATH, params={"environment": "live"})

    # Assert
    assert resp.status_code == 422
    assert calls == []


def test_strategies_name_the_ones_started_without_the_gates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=RESPONSES[request.url.path])

    body = _client(handler).get(STRATEGIES_PATH).json()

    assert body["gates_skipped"] == SKIPPED


def test_an_unreachable_promotion_svc_becomes_an_error_slot() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "promotion.test":
            return httpx.Response(503, json={"detail": "down"})
        return httpx.Response(200, json=RESPONSES[request.url.path])

    body = _client(handler).get(STRATEGIES_PATH).json()

    assert body["strategies"] == REGISTRY
    assert "error" in body["gates_skipped"]
