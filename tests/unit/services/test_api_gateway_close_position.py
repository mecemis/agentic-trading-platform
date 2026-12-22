"""API gateway: close a strategy's paper position by hand, and optionally pause it.

The dashboard names the strategy and symbol; the gateway asks the runner to
close it (the runner prices it, sends it through the risk gate and publishes
only an approved close) with the configured operator as the actor. An active
strategy would open again on its next signal, so the gateway pauses it when
asked, and only once the close was approved. Each close is audited.
"""

from __future__ import annotations

import json
from collections.abc import Coroutine
from typing import Any

import httpx
import pytest
from api_gateway.routes import strategies
from api_gateway.service_urls import ServiceURLs
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

URLS = ServiceURLs()
PATH = "/api/v1/strategies/trend-v1/close-position"


class _Bus:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def publish_event(self, subject: str, envelope: Any) -> Coroutine[Any, Any, None]:
        self.events.append((subject, envelope))

        async def _done() -> None:
            return None

        return _done()


@pytest.fixture()
def bus(monkeypatch: pytest.MonkeyPatch) -> _Bus:
    recording = _Bus()
    monkeypatch.setattr(strategies, "get_nats", lambda: recording)
    return recording


def _wire(verdict: str = "approved", runner_status: int = 200) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url) == f"{URLS.strategy_runner}/api/v1/runner/close":
            body = {"verdict": verdict, "detail": None, "intent_id": "i-1"}
            return httpx.Response(runner_status, json=body if runner_status == 200 else {"detail": "no position"})
        return httpx.Response(200, json={"strategy_id": "trend-v1", "is_active": False})

    strategies.init_strategy_routes(URLS, httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="op")
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(strategies.router)
    return TestClient(app)


def test_an_approved_close_pauses_the_strategy_when_asked(bus: _Bus) -> None:
    seen = _wire()

    response = _client().post(PATH, json={"symbol": "BTC-USDT", "pause_strategy": True})

    assert response.status_code == 200
    assert response.json() == {"verdict": "approved", "detail": None, "intent_id": "i-1", "paused": True}
    close, pause = seen
    assert json.loads(close.content) == {"strategy_id": "trend-v1", "symbol": "BTC-USDT", "actor": "op"}
    assert (pause.method, str(pause.url)) == ("PATCH", f"{URLS.strategy_registry}/api/v1/strategies/trend-v1")
    assert json.loads(pause.content) == {"is_active": False}
    [(subject, envelope)] = bus.events
    assert subject == "audit.admin.position_closed_manually"
    assert dict(envelope.metadata)["target"] == "trend-v1"


def test_without_pause_only_the_close_is_sent(bus: _Bus) -> None:
    seen = _wire()

    response = _client().post(PATH, json={"symbol": "BTC-USDT", "pause_strategy": False})

    assert response.json()["paused"] is False
    assert [str(r.url) for r in seen] == [f"{URLS.strategy_runner}/api/v1/runner/close"]


def test_a_rejected_close_does_not_pause(bus: _Bus) -> None:
    seen = _wire(verdict="rejected")

    response = _client().post(PATH, json={"symbol": "BTC-USDT", "pause_strategy": True})

    assert response.json()["paused"] is False
    assert len(seen) == 1


def test_the_runners_refusal_passes_through(bus: _Bus) -> None:
    _wire(runner_status=404)

    response = _client().post(PATH, json={"symbol": "BTC-USDT"})

    assert response.status_code == 404
    assert bus.events == []
