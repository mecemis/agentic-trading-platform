"""API gateway: draft a rules strategy from a description, through llm-research-svc.

The gateway passes the body on and returns the draft; it creates nothing. A
model can take a while, so the call waits up to two minutes, and a timeout is
a 504 the dashboard can show.
"""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.routes import strategies
from api_gateway.service_urls import ServiceURLs
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

URLS = ServiceURLs()
BODY = {"text": "buy BTC when RSI(14) drops under 25", "language": "tr", "symbol": "BTC-USDT"}


def _client(handler: httpx.MockTransport) -> TestClient:
    strategies.init_strategy_routes(URLS, httpx.AsyncClient(transport=handler), operator_name="op")
    app = FastAPI()
    app.include_router(strategies.router)
    return TestClient(app)


def test_the_draft_request_is_passed_on_and_answered() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True, "draft": {"name": "x"}, "backend": "b", "model": "m"})

    response = _client(httpx.MockTransport(handler)).post("/api/v1/strategies/draft", json=BODY)

    assert response.status_code == 200
    assert response.json()["ok"] is True
    [request] = seen
    assert str(request.url) == f"{URLS.llm_research}/strategy-draft"
    assert json.loads(request.content) == BODY
    assert request.extensions["timeout"]["read"] == 120.0


def test_a_slow_model_is_a_gateway_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    response = _client(httpx.MockTransport(handler)).post("/api/v1/strategies/draft", json=BODY)

    assert response.status_code == 504
