"""The gateway's advisor proxy: the dashboard's Advisor page asks through it."""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.routes.advisor import init_advisor_routes, router
from api_gateway.service_urls import ServiceURLs
from fastapi import FastAPI

pytestmark = pytest.mark.unit

ANSWER = {"thread_id": "t1", "answer": "It rejects new intents.", "citations": ["risk.py::kill"], "refused": False}


def _app(handler: httpx.MockTransport) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    init_advisor_routes(ServiceURLs(advisor="http://advisor:8021"), httpx.AsyncClient(transport=handler))
    return app


async def _post(app: FastAPI, path: str, body: dict[str, object]) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        return await client.post(path, json=body)


async def test_a_question_is_forwarded_to_the_advisor_and_its_answer_returned() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ANSWER)

    response = await _post(_app(httpx.MockTransport(handle)), "/api/v1/advisor/ask", {"question": "Kill switch?"})

    assert response.status_code == 200 and response.json() == ANSWER
    assert str(seen[0].url) == "http://advisor:8021/api/v1/advisor/ask"
    assert json.loads(seen[0].content) == {"question": "Kill switch?", "thread_id": None}


async def test_a_reply_to_a_clarifying_question_goes_to_the_reply_route() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=ANSWER)

    response = await _post(
        _app(httpx.MockTransport(handle)), "/api/v1/advisor/reply", {"thread_id": "t1", "text": "the first"}
    )

    assert response.status_code == 200 and seen == ["/api/v1/advisor/reply"]


async def test_an_advisor_that_is_not_running_is_a_502_with_how_to_start_it() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    response = await _post(_app(httpx.MockTransport(handle)), "/api/v1/advisor/ask", {"question": "Q?"})

    assert response.status_code == 502
    assert "advisor serve" in response.json()["detail"]


async def test_the_advisors_own_errors_pass_through() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"detail": "rate limited"})

    response = await _post(_app(httpx.MockTransport(handle)), "/api/v1/advisor/ask", {"question": "Q?"})

    assert response.status_code == 429 and response.json()["detail"] == "rate limited"


async def test_an_empty_or_huge_question_is_refused_before_it_is_forwarded() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not be called")

    app = _app(httpx.MockTransport(handle))

    assert (await _post(app, "/api/v1/advisor/ask", {"question": ""})).status_code == 422
    assert (await _post(app, "/api/v1/advisor/ask", {"question": "x" * 5000})).status_code == 422
