"""V4 — the gateway's market-regime proxy."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.market_regime import init_market_regime_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA = "http://market-data.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_market_regime_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_the_latest_read_is_forwarded() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"markets": [{"market": "bist", "risk_budget": 0.64}]})

    response = _client(handler).get("/api/v1/market-regime")

    assert response.status_code == 200
    assert seen == ["/api/v1/market-regime"]
    assert response.json()["markets"][0]["risk_budget"] == 0.64


def test_the_reasoning_survives_the_hop() -> None:
    """The budget's reason is as much the payload as the number: a multiplier a
    reader cannot interrogate is one they follow blindly or ignore."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"markets": [{"market": "us", "risk_budget": 0.85, "risk_budget_reason": "thin premium"}]},
        )

    body = _client(handler).get("/api/v1/market-regime").json()

    assert body["markets"][0]["risk_budget_reason"] == "thin premium"


def test_history_forwards_its_limit() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"market": "bist", "days": []})

    _client(handler).get("/api/v1/market-regime/bist", params={"limit": 30})

    assert "limit=30" in seen["url"]


def test_an_unknown_market_survives_as_a_400() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"detail": "xetra is not a covered market (bist, us)"})

    response = _client(handler).get("/api/v1/market-regime/xetra")

    assert response.status_code == 400
    assert "not a covered market" in response.json()["detail"]
