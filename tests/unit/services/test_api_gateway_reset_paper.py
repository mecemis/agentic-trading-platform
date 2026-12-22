"""``POST /admin/reset-paper``: one call starts the paper account over.

A reset used to clear paper-execution and portfolio-state only. The risk
engine kept the old peak equity (a fresh 100,000 against a 107,996 peak reads
as a 7.4 % drawdown), the runner kept barriers for positions that no longer
exist, and approved strategies re-entered at once. Now the gateway pauses the
approved strategies first, resets the two books, then the risk book at the new
equity, then the runner's barriers, and reports each step.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from api_gateway.routes import admin
from api_gateway.service_urls import ServiceURLs

pytestmark = pytest.mark.unit

URLS = ServiceURLs()
_APPROVED = [
    {"strategy_id": "trend-v1", "is_active": True},
    {"strategy_id": "idle-v1", "is_active": False},
    {"strategy_id": "rsi-v1", "is_active": True},
]


class _Bus:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def publish_event(self, subject: str, envelope: Any) -> Any:
        self.events.append((subject, envelope))

        async def _done() -> None:
            return None

        return _done()


@pytest.fixture()
def bus(monkeypatch: pytest.MonkeyPatch) -> _Bus:
    recording = _Bus()
    monkeypatch.setattr(admin, "get_nats", lambda: recording)
    return recording


def _wire(failing: str | None = None) -> list[httpx.Request]:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = str(request.url)
        if failing and failing in url:
            return httpx.Response(500, json={"detail": "boom"})
        if request.method == "GET" and url.startswith(f"{URLS.strategy_registry}/api/v1/strategies/"):
            return httpx.Response(200, json={"items": _APPROVED, "total": len(_APPROVED)})
        if url == f"{URLS.portfolio_state}/api/v1/portfolio/reset":
            return httpx.Response(200, json={"status": "reset", "environment": "paper", "initial_equity": "100000"})
        if url == f"{URLS.strategy_runner}/api/v1/runner/barriers/clear":
            return httpx.Response(200, json={"cleared": 1})
        return httpx.Response(200, json={"status": "ok"})

    admin.init_admin_routes(URLS, httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="alice")
    return calls


def _reset() -> Any:
    return asyncio.run(admin.reset_paper(admin.PaperResetRequest(environment="paper")))


def _step(request: httpx.Request) -> str:
    url = str(request.url)
    if request.method == "GET":
        return "list"
    if request.method == "PATCH":
        return f"pause:{url.rsplit('/', 1)[-1]}"
    for name, marker in (
        ("paper", "/api/v1/paper/reset"),
        ("portfolio", "/api/v1/portfolio/reset"),
        ("risk", "/api/v1/risk/state/reset"),
        ("runner", "/api/v1/runner/barriers/clear"),
    ):
        if url.endswith(marker):
            return name
    return url


def test_reset_paper_pauses_resets_and_clears_in_order(bus: _Bus) -> None:
    calls = _wire()

    response = _reset()

    steps = [_step(c) for c in calls]
    assert steps[:3] == ["list", "pause:trend-v1", "pause:rsi-v1"]
    assert set(steps[3:5]) == {"paper", "portfolio"}
    assert steps[5:] == ["risk", "runner"]
    list_call = calls[0]
    assert list_call.url.params["stage"] == "approved"
    assert all(json.loads(c.content) == {"is_active": False} for c in calls if c.method == "PATCH")
    risk_call = next(c for c in calls if _step(c) == "risk")
    assert json.loads(risk_call.content) == {"environment": "paper", "equity": 100000.0}
    assert response.status == "reset_complete"
    assert response.details["paused_strategies"] == ["trend-v1", "rsi-v1"]
    assert len(bus.events) == 1


def test_reset_paper_reports_a_failed_step_and_still_clears_the_runner(bus: _Bus) -> None:
    calls = _wire(failing="/api/v1/risk/state/reset")

    response = _reset()

    assert response.status == "partial_failure"
    assert "error" in response.details["risk_engine"]
    assert "runner" in [_step(c) for c in calls]


def test_without_the_new_equity_the_risk_book_is_not_reset(bus: _Bus) -> None:
    calls = _wire(failing="/api/v1/portfolio/reset")

    response = _reset()

    assert response.status == "partial_failure"
    assert "risk" not in [_step(c) for c in calls]
    assert "error" in response.details["risk_engine"]
