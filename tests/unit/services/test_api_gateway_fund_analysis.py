"""F5 — the gateway's fund-analysis proxy.

The failure that matters is forwarding incompletely. A field this module does
not declare is silently dropped rather than rejected — an analysis quietly
ignoring the requested language has happened on this platform before — so the
proxy model must mirror the downstream request field for field.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.fund_analysis import init_fund_analysis_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

LLM = "http://llm-research.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_fund_analysis_routes(ServiceURLs(llm_research=LLM), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_every_request_field_reaches_the_downstream() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        seen["path"] = request.url.path
        return httpx.Response(200, json={"analysis": {}})

    client = _client(handler)
    client.post(
        "/api/v1/fund-analysis/AAV/analyze",
        json={"requested_by": "operator", "backend": "claude", "language": "tr", "window": "3y"},
    )
    assert seen["path"] == "/fund-analysis/AAV/analyze"
    assert seen["backend"] == "claude"
    # The two most droppable fields, and the two whose loss is silent: the read
    # would come back in the wrong language, over the wrong window, with no error.
    assert seen["language"] == "tr"
    assert seen["window"] == "3y"


def test_defaults_are_sent_explicitly_when_no_body_is_given() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"analysis": {}})

    client = _client(handler)
    client.post("/api/v1/fund-analysis/rotation/analyze")
    assert seen["requested_by"] == "operator"
    assert seen["backend"] is None
    assert seen["language"] == "en"


def test_an_unknown_window_is_refused_rather_than_passed_through() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"analysis": {}})

    client = _client(handler)
    response = client.post("/api/v1/fund-analysis/AAV/analyze", json={"window": "10y"})
    assert response.status_code == 422


def test_a_downstream_refusal_reaches_the_page_with_its_reason() -> None:
    """422 here is the "this fund has no measurements to reason against" case,
    which the page must show rather than flatten into a generic failure."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "TKM is not in the TEFAS-traded set"})

    client = _client(handler)
    response = client.post("/api/v1/fund-analysis/TKM/analyze")
    assert response.status_code == 422
    assert "not in the TEFAS-traded set" in response.json()["detail"]


def test_an_unreachable_backend_is_a_502() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = _client(handler)
    assert client.get("/api/v1/fund-analysis/backends").status_code == 502


def test_the_forecast_proxy_forwards_the_board_size_and_the_language() -> None:
    """A dropped `limit` would silently change how many funds the model sees,
    and a dropped `language` would return English prose to a Turkish page."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        seen["path"] = request.url.path
        return httpx.Response(200, json={"analysis": {}, "logged": 3})

    client = _client(handler)
    response = client.post(
        "/api/v1/fund-analysis/forecast/analyze",
        json={"requested_by": "operator", "backend": "claude", "language": "tr", "limit": 25},
    )
    assert response.status_code == 200
    assert seen["path"] == "/fund-analysis/forecast/analyze"
    assert seen["limit"] == 25
    assert seen["language"] == "tr"
    assert seen["backend"] == "claude"


def test_the_forecast_route_is_not_read_as_a_fund_code() -> None:
    """`/{fon_kodu}/analyze` is declared after it; if it won, a forecast request
    would quietly become a single-fund read for a fund called "forecast"."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"analysis": {}})

    client = _client(handler)
    client.post("/api/v1/fund-analysis/forecast/analyze", json={})
    assert seen == ["/fund-analysis/forecast/analyze"]
