"""V3 — the gateway's value-screen proxy.

The filters must survive the hop. A dropped ``verdict`` turns a request for the
undervalued names into the whole ranking, and a dropped ``include_excluded``
turns a diagnostic request into the ordinary one — both silently, both looking
like a working call.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.value_screen import init_value_screen_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA = "http://market-data.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_value_screen_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_every_filter_is_forwarded() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"market": "bist", "companies": []})

    response = _client(handler).get(
        "/api/v1/value-screen/bist",
        params={"verdict": "undervalued", "sector": "BANKALAR", "as_of": "2026-06-30", "limit": 25},
    )

    assert response.status_code == 200
    assert "verdict=undervalued" in seen["url"]
    assert "sector=BANKALAR" in seen["url"]
    assert "as_of=2026-06-30" in seen["url"]
    assert "limit=25" in seen["url"]


def test_an_absent_filter_is_dropped_not_sent_empty() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"market": "us", "companies": []})

    _client(handler).get("/api/v1/value-screen/us")

    assert "verdict" not in seen["url"]
    assert "sector" not in seen["url"]
    assert "as_of" not in seen["url"]


def test_the_excluded_flag_reaches_downstream() -> None:
    """ "Why isn't X on the list" is answered by this flag; dropped, the answer
    is silently the ordinary ranking again."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"companies": []})

    _client(handler).get("/api/v1/value-screen/us", params={"include_excluded": "true"})

    assert "include_excluded=true" in seen["url"]


def test_coverage_is_not_read_as_a_market_name() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"markets": []})

    assert _client(handler).get("/api/v1/value-screen/coverage").status_code == 200
    assert seen == ["/api/v1/value-screen/coverage"]


def test_an_unknown_market_survives_as_a_400() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"detail": "xetra is not a covered market (bist, us)"})

    response = _client(handler).get("/api/v1/value-screen/xetra")

    assert response.status_code == 400
    assert "not a covered market" in response.json()["detail"]
