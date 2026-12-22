"""API gateway: advance or approve a strategy from the dashboard, through promotion-svc.

The dashboard names a strategy and a backtest run, nothing more: the gateway
forwards that to promotion-svc with the configured operator as the actor, and
promotion-svc reads the run, runs the gates and records the stage. The
gateway never writes a stage to the registry itself. Each change is audited.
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

STATE = {"strategy_id": "my-breakout-v1", "stage": "backtested", "next_stage": "wf_validated"}


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def publish_event(self, subject: str, envelope: Any) -> Coroutine[Any, Any, None]:
        self.events.append((subject, envelope))

        async def _done() -> None:
            return None

        return _done()


@pytest.fixture()
def bus(monkeypatch: pytest.MonkeyPatch) -> _RecordingBus:
    recording = _RecordingBus()
    monkeypatch.setattr(strategies, "get_nats", lambda: recording)
    return recording


def _wire(status: int = 200, body: Any = None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body if body is not None else STATE)

    strategies.init_strategy_routes(
        ServiceURLs(), httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="op"
    )
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(strategies.router)
    return TestClient(app)


def test_the_promotion_state_comes_from_promotion_svc() -> None:
    seen = _wire()
    response = _client().get("/api/v1/strategies/my-breakout-v1/promotion")
    assert response.json() == STATE
    assert str(seen[0].url) == "http://localhost:8011/api/v1/promotion/strategies/my-breakout-v1"


def test_advance_forwards_only_the_run_and_the_operator(bus: _RecordingBus) -> None:
    seen = _wire()

    response = _client().post("/api/v1/strategies/my-breakout-v1/advance", json={"job_id": "run-1"})

    assert response.status_code == 200
    assert str(seen[0].url) == "http://localhost:8011/api/v1/promotion/strategies/my-breakout-v1/advance"
    assert json.loads(seen[0].content) == {"job_id": "run-1", "operator": "op"}
    subject, envelope = bus.events[0]
    assert subject == "audit.admin.strategy_advanced"
    assert envelope.payload == {"strategy_id": "my-breakout-v1", "job_id": "run-1", "stage": "backtested"}


def test_approve_forwards_the_note(bus: _RecordingBus) -> None:
    seen = _wire(body={**STATE, "stage": "approved"})

    response = _client().post(
        "/api/v1/strategies/my-breakout-v1/approve", json={"job_id": "run-9", "note": "paper only"}
    )

    assert response.status_code == 200
    assert json.loads(seen[0].content) == {"job_id": "run-9", "note": "paper only", "operator": "op"}
    assert bus.events[0][0] == "audit.admin.strategy_approved"


def test_the_caller_cannot_send_evidence_or_a_stage() -> None:
    seen = _wire()
    client = _client()
    for extra in ({"trades": []}, {"target_stage": "approved"}, {"operator": "someone-else"}):
        response = client.post("/api/v1/strategies/my-breakout-v1/advance", json={"job_id": "run-1", **extra})
        assert response.status_code == 422, extra
    assert seen == []


def test_a_refusal_from_promotion_svc_is_passed_through(bus: _RecordingBus) -> None:
    detail = {"reason": "Failed gates: min_dsr", "blocking": ["min_dsr"], "failures": ["DSR None < 0.5"]}
    _wire(status=422, body={"detail": detail})

    response = _client().post("/api/v1/strategies/my-breakout-v1/advance", json={"job_id": "run-1"})

    assert response.status_code == 422
    assert response.json()["detail"] == detail
    assert bus.events == []


def test_an_unreachable_promotion_svc_is_502() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    strategies.init_strategy_routes(ServiceURLs(), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    response = _client().get("/api/v1/strategies/my-breakout-v1/promotion")
    assert response.status_code == 502


def test_the_paper_runners_decisions_for_a_strategy_come_from_strategy_runner() -> None:
    decisions = {"decisions": [{"strategy_id": "my-breakout-v1", "action": "hold"}]}
    seen = _wire(body=decisions)
    response = _client().get("/api/v1/strategies/my-breakout-v1/runner")
    assert response.json() == decisions
    assert str(seen[0].url) == "http://localhost:8022/api/v1/runner/decisions?strategy_id=my-breakout-v1&limit=20"
