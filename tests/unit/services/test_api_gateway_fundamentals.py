"""V2 — the gateway's derived-fundamentals proxy.

``as_of`` is the parameter that must survive the hop. Dropped, a request for what
was public on a past date silently returns today's figures, and a backtest built
on it gains hindsight with nothing anywhere reporting a problem.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.fundamentals import init_fundamentals_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA = "http://market-data.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_fundamentals_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_as_of_is_forwarded() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"market": "bist", "companies": []})

    response = _client(handler).get("/api/v1/fundamentals/bist", params={"as_of": "2024-06-30"})

    assert response.status_code == 200
    assert "as_of=2024-06-30" in seen["url"]


def test_an_absent_as_of_is_dropped_not_sent_empty() -> None:
    """httpx serialises None as an EMPTY STRING, which FastAPI binds as a real
    value — here an unparseable date, so a valid call would 422."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"market": "us", "companies": []})

    _client(handler).get("/api/v1/fundamentals/us")

    assert "as_of" not in seen["url"]


def test_fixed_routes_are_not_read_as_market_names() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={})

    client = _client(handler)
    assert client.get("/api/v1/fundamentals/coverage").status_code == 200
    assert client.get("/api/v1/fundamentals/recycled").status_code == 200

    assert seen == ["/api/v1/fundamentals/coverage", "/api/v1/fundamentals/recycled"]


def test_a_company_path_reaches_the_company_route() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"market": "bist", "symbol": "THYAO", "periods": []})

    _client(handler).get("/api/v1/fundamentals/bist/THYAO")

    assert seen == ["/api/v1/fundamentals/bist/THYAO"]


def test_an_unknown_market_survives_as_a_400() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"detail": "xetra is not a covered market (bist, us)"})

    response = _client(handler).get("/api/v1/fundamentals/xetra")

    assert response.status_code == 400
    assert "not a covered market" in response.json()["detail"]
