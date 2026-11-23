"""V1b — the gateway's US-fundamentals proxy.

The dropped parameter that matters here is ``as_of``. Silently lost, a
point-in-time request becomes one that reads figures restated years later, with
no error anywhere and a backtest that quietly gains hindsight.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.us_fundamentals import init_us_fundamentals_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA = "http://market-data.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_us_fundamentals_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_as_of_is_forwarded() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"symbol": "AAPL", "facts": []})

    response = _client(handler).get("/api/v1/us-fundamentals/AAPL", params={"as_of": "2019-06-30"})

    assert response.status_code == 200
    assert "as_of=2019-06-30" in seen["url"]


def test_an_absent_as_of_is_dropped_not_sent_empty() -> None:
    """httpx serialises None as an EMPTY STRING, which FastAPI then binds as a
    real value — here that would be an unparseable date, a 422 on a valid call."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"symbol": "AAPL", "facts": []})

    _client(handler).get("/api/v1/us-fundamentals/AAPL")

    assert "as_of" not in seen["url"]


def test_concept_filter_is_forwarded() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"symbol": "AAPL", "facts": []})

    _client(handler).get("/api/v1/us-fundamentals/AAPL", params={"concept": "revenue"})

    assert "concept=revenue" in seen["url"]


def test_fixed_routes_are_not_read_as_tickers() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={})

    client = _client(handler)
    assert client.get("/api/v1/us-fundamentals/coverage").status_code == 200
    assert client.get("/api/v1/us-fundamentals/concepts").status_code == 200

    assert seen == ["/api/v1/us-fundamentals/coverage", "/api/v1/us-fundamentals/concepts"]


def test_a_downstream_404_survives_the_hop() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "NOPE has no SEC filer mapped in the tracked universe"})

    response = _client(handler).get("/api/v1/us-fundamentals/NOPE")

    assert response.status_code == 404
    assert "no SEC filer mapped" in response.json()["detail"]
