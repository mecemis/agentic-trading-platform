"""API gateway: each AI job's source and model reach llm-research-svc, audited."""

from __future__ import annotations

import json
from collections.abc import Coroutine
from typing import Any

import httpx
import pytest
from api_gateway.routes import admin
from api_gateway.service_urls import ServiceURLs
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit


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
    monkeypatch.setattr(admin, "get_nats", lambda: recording)
    return recording


@pytest.fixture()
def requests() -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"tasks": []})

    admin.init_admin_routes(
        ServiceURLs(), httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="op"
    )
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(admin.router)
    return TestClient(app)


def test_listing_forwards_to_the_research_service(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().get("/api/v1/admin/research/tasks")

    assert response.status_code == 200
    assert (requests[0].method, requests[0].url.path) == ("GET", "/control/tasks")
    assert bus.events == []


def test_setting_a_job_forwards_the_pick_and_audits_it(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().put("/api/v1/admin/research/tasks/advisor", json={"backend": "codex", "model": "c2"})

    assert response.status_code == 200
    assert (requests[0].method, requests[0].url.path) == ("PUT", "/control/tasks/advisor")
    assert json.loads(requests[0].content) == {"backend": "codex", "model": "c2"}
    [(_, envelope)] = bus.events
    assert envelope.event_type == "audit.admin.research_task_llm_set"
    assert dict(envelope.metadata) == {"actor": "op", "target": "advisor"}


def test_clearing_a_job_forwards_nulls(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().put("/api/v1/admin/research/tasks/advisor", json={"backend": None, "model": None})

    assert response.status_code == 200
    assert json.loads(requests[0].content) == {"backend": None, "model": None}


def test_a_malformed_job_name_never_reaches_the_service(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().put("/api/v1/admin/research/tasks/Ad..visor", json={"backend": "codex"})

    assert response.status_code == 422
    assert requests == []
    assert bus.events == []


def test_unknown_fields_are_refused(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().put("/api/v1/admin/research/tasks/advisor", json={"backend": "codex", "api_key": "x"})

    assert response.status_code == 422
    assert requests == []
