"""API gateway: promotion gates from Settings, and starting a strategy without the gates.

The gateway forwards to promotion-svc, which validates and stores; each change
is audited with what was saved. A refusal's detail passes through unchanged.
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

PROMOTION = "http://localhost:8011"
VIEW = {"stages": {"approved": {"values": {}, "defaults": {}, "custom": False}}, "bounds": {}}
VALUES = {
    "min_trades": 12,
    "min_sharpe": 0.4,
    "max_drawdown_pct": 30.0,
    "min_win_rate": 0.25,
    "min_profit_factor": 1.05,
    "min_psr": 0.5,
    "min_dsr": 0.4,
}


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
        return httpx.Response(status, json=body if body is not None else VIEW)

    strategies.init_strategy_routes(
        ServiceURLs(), httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="op"
    )
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(strategies.router)
    app.include_router(strategies.gates_router)
    return TestClient(app)


def test_the_gates_come_from_promotion_svc() -> None:
    seen = _wire()
    assert _client().get("/api/v1/admin/promotion-gates").json() == VIEW
    assert str(seen[0].url) == f"{PROMOTION}/api/v1/promotion/gates"


def test_saving_gates_forwards_them_and_is_audited(bus: _RecordingBus) -> None:
    seen = _wire()

    resp = _client().put("/api/v1/admin/promotion-gates/approved", json=VALUES)

    assert resp.status_code == 200
    assert (seen[0].method, str(seen[0].url)) == ("PUT", f"{PROMOTION}/api/v1/promotion/gates/approved")
    assert json.loads(seen[0].content) == VALUES
    subject, envelope = bus.events[-1]
    assert subject == "audit.admin.promotion_gates_changed"
    assert envelope.payload == {"stage": "approved", "values": VALUES}


def test_a_refused_save_passes_the_detail_through_and_is_not_audited(bus: _RecordingBus) -> None:
    _wire(status=422, body={"detail": [{"loc": ["body", "min_dsr"], "msg": "too big"}]})

    resp = _client().put("/api/v1/admin/promotion-gates/approved", json={**VALUES, "min_dsr": 3})

    assert resp.status_code == 422
    assert resp.json()["detail"][0]["loc"] == ["body", "min_dsr"]
    assert bus.events == []


def test_resetting_gates_is_audited(bus: _RecordingBus) -> None:
    seen = _wire()

    resp = _client().delete("/api/v1/admin/promotion-gates/backtested")

    assert resp.status_code == 200
    assert (seen[0].method, str(seen[0].url)) == ("DELETE", f"{PROMOTION}/api/v1/promotion/gates/backtested")
    assert bus.events[-1][0] == "audit.admin.promotion_gates_reset"
    assert bus.events[-1][1].payload == {"stage": "backtested"}


def test_an_unknown_step_is_refused_before_any_call() -> None:
    seen = _wire()
    assert _client().put("/api/v1/admin/promotion-gates/sandbox", json=VALUES).status_code == 422
    assert seen == []


def test_skip_gates_forwards_the_operator_and_note_and_is_audited(bus: _RecordingBus) -> None:
    seen = _wire(body={"strategy_id": "my-v1", "stage": "approved", "gates_skipped": True})

    resp = _client().post("/api/v1/strategies/my-v1/skip-gates", json={"note": "just try it"})

    assert resp.status_code == 200
    assert str(seen[0].url) == f"{PROMOTION}/api/v1/promotion/strategies/my-v1/skip-gates"
    assert json.loads(seen[0].content) == {"operator": "op", "note": "just try it"}
    subject, envelope = bus.events[-1]
    assert subject == "audit.admin.strategy_gates_skipped"
    assert envelope.payload == {"strategy_id": "my-v1", "stage": "approved", "note": "just try it"}


def test_skip_gates_without_a_note() -> None:
    seen = _wire(body={"stage": "approved"})
    assert _client().post("/api/v1/strategies/my-v1/skip-gates", json={}).status_code == 200
    assert json.loads(seen[0].content) == {"operator": "op", "note": None}


def test_a_refused_skip_passes_through(bus: _RecordingBus) -> None:
    _wire(status=409, body={"detail": "a strategy at 'approved' cannot be started without the gates"})

    resp = _client().post("/api/v1/strategies/my-v1/skip-gates", json={})

    assert resp.status_code == 409
    assert "cannot be started" in resp.json()["detail"]
    assert bus.events == []
