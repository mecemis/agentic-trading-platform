"""API gateway: an analysis window's one-off model reaches llm-research-svc.

Each proxy re-declares the downstream request body, so a field it does not
declare is dropped without a word. These tests pin ``model`` on every window
that offers a model choice, and the two source lists added for the news and
strategy-draft windows.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from api_gateway.routes import market_analysis, narrative_analysis, news, squeeze_analysis, strategies
from api_gateway.service_urls import ServiceURLs
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

URLS = ServiceURLs()


def _client(seen: list[httpx.Request]) -> TestClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    market_analysis.init_market_analysis_routes(URLS, http)
    squeeze_analysis.init_squeeze_analysis_routes(URLS, http)
    narrative_analysis.init_narrative_analysis_routes(URLS, http)
    news.init_news_routes(URLS, http)
    strategies.init_strategy_routes(URLS, http, operator_name="op")
    app = FastAPI()
    for module in (market_analysis, squeeze_analysis, narrative_analysis, news, strategies):
        app.include_router(module.router)
    return TestClient(app)


PICK = {"backend": "codex", "model": "gpt-6.1"}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/market-analysis/BTC-USDT/analyze", PICK),
        ("/api/v1/market-analysis/BTC-USDT/fuse", {**PICK, "bias": {"direction": "up", "score": 0.5}}),
        ("/api/v1/squeeze-analysis/BTC-USDT/analyze", PICK),
        ("/api/v1/squeeze-analysis/batch", {**PICK, "symbols": ["BTC-USDT"]}),
        ("/api/v1/narrative-analysis/opportunities/analyze", PICK),
        ("/api/v1/news/synthesis/BTC-USDT", PICK),
        ("/api/v1/news/articles/00000000-0000-0000-0000-000000000000/analyze", PICK),
        ("/api/v1/strategies/draft", {**PICK, "text": "buy BTC when RSI(14) drops under 25"}),
    ],
)
def test_the_window_model_is_passed_on(path: str, body: dict[str, Any]) -> None:
    seen: list[httpx.Request] = []

    response = _client(seen).post(path, json=body)

    assert response.status_code in (200, 202), response.text
    [request] = seen
    sent = json.loads(request.content)
    assert (sent["backend"], sent["model"]) == ("codex", "gpt-6.1")


@pytest.mark.parametrize(
    ("path", "downstream"),
    [
        ("/api/v1/news/backends?job=synthesis", "/news/backends?job=synthesis"),
        ("/api/v1/news/backends", "/news/backends?job=analysis"),
        ("/api/v1/strategies/draft/backends", "/strategy-draft/backends"),
    ],
)
def test_the_new_source_lists_are_passed_on(path: str, downstream: str) -> None:
    seen: list[httpx.Request] = []

    response = _client(seen).get(path)

    assert response.status_code == 200, response.text
    [request] = seen
    assert str(request.url) == f"{URLS.llm_research}{downstream}"


def test_the_news_source_list_refuses_a_job_it_does_not_serve() -> None:
    assert _client([]).get("/api/v1/news/backends?job=tarot").status_code == 422
