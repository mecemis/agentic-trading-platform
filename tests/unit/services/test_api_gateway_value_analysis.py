"""V5 — the gateway's value-analysis proxy.

The rule this file exists for: the proxy body model must mirror every downstream
request field. A field missing here is silently dropped rather than rejected,
and this platform has already shipped an analysis that quietly ignored the
requested language.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.value_analysis import AnalyzeProxyRequest, init_value_analysis_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

LLM_RESEARCH = "http://llm-research.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_value_analysis_routes(ServiceURLs(llm_research=LLM_RESEARCH), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_the_proxy_mirrors_the_downstream_request_fields() -> None:
    """Downstream ``AnalyzeRequest`` carries requested_by, backend and language."""
    fields = set(AnalyzeProxyRequest.model_fields)

    assert fields == {"requested_by", "backend", "language"}


def test_language_and_backend_are_forwarded() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.read().decode()
        return httpx.Response(200, json={"symbol": "TUPRS", "analysis": {}})

    response = _client(handler).post(
        "/api/v1/value-analysis/bist/TUPRS/analyze",
        json={"requested_by": "operator", "backend": "claude", "language": "tr"},
    )

    assert response.status_code == 200
    assert seen["path"] == "/value-analysis/bist/TUPRS/analyze"
    assert '"language":"tr"' in seen["body"].replace(" ", "")
    assert '"backend":"claude"' in seen["body"].replace(" ", "")


def test_a_bodyless_call_still_sends_the_defaults() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.read().decode()
        return httpx.Response(200, json={})

    _client(handler).post("/api/v1/value-analysis/us/AAPL/analyze")

    assert "requested_by" in seen["body"]
    assert "language" in seen["body"]


def test_backends_are_proxied_for_the_dropdown() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/value-analysis/backends"
        return httpx.Response(200, json={"backends": ["claude"], "default": "claude", "available": True})

    body = _client(handler).get("/api/v1/value-analysis/backends").json()

    assert body["default"] == "claude"


def test_a_downstream_404_survives_the_hop() -> None:
    """A company that is not in the screen must stay a 404 with its reason, not
    become a generic 502."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "NOPE is not in the bist screen"})

    response = _client(handler).post("/api/v1/value-analysis/bist/NOPE/analyze")

    assert response.status_code == 404
    assert "not in the bist screen" in response.text
