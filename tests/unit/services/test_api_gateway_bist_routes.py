"""V1 — the gateway's BIST proxy, statements included.

The proxy exists to forward, and the failure that matters is forwarding
incompletely: a query parameter this module does not declare is silently
dropped rather than rejected, so an unforwarded ``kalemler`` turns a request for
three line items into a request for all 147 with no error anywhere.

Route order is the second thing pinned here. ``/{ticker}`` is declared last
because "coverage", "board" and "financials" are all plausible ticker shapes,
and if it won they would 404 on routes that plainly exist.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.bist import init_bist_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA = "http://market-data.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_bist_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_statements_forward_the_item_filter() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"ticker": "THYAO", "lines": []})

    response = _client(handler).get("/api/v1/bist/THYAO/financials", params={"kalemler": "3C,3D"})

    assert response.status_code == 200
    assert seen["url"].endswith("/api/v1/bist/THYAO/financials?kalemler=3C%2C3D")


def test_an_absent_item_filter_is_dropped_not_sent_empty() -> None:
    """httpx serialises a None parameter as an EMPTY STRING, which FastAPI then
    binds as a real value — an empty filter downstream, not an absent one."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"ticker": "THYAO", "lines": []})

    _client(handler).get("/api/v1/bist/THYAO/financials")

    assert "kalemler" not in seen["url"]


def test_statement_coverage_is_not_read_as_a_ticker() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"sirket": 628, "satir": 3_100_000})

    response = _client(handler).get("/api/v1/bist/financials/coverage")

    assert response.status_code == 200
    assert seen == ["/api/v1/bist/financials/coverage"]


def test_a_downstream_404_survives_the_hop() -> None:
    """An unknown company must stay a 404 with its reason, not become a 502."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "NOPE is not a stored BIST line"})

    response = _client(handler).get("/api/v1/bist/NOPE/financials")

    assert response.status_code == 404
    assert "not a stored BIST line" in response.json()["detail"]
