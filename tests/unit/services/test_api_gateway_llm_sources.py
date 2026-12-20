"""API gateway: the dashboard's LLM sources reach llm-research-svc, audited.

Only an OpenAI-compatible API can be added, and its key never travels this
way: the body refuses unknown fields, so a key cannot be sent by mistake.
"""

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
        return httpx.Response(200, json={"sources": [], "key_env_prefix": "LLM_KEY_"})

    admin.init_admin_routes(
        ServiceURLs(), httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="op"
    )
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(admin.router)
    return TestClient(app)


def test_listing_forwards_to_the_research_service(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().get("/api/v1/admin/research/sources")

    assert response.status_code == 200
    assert (requests[0].method, requests[0].url.path) == ("GET", "/sources")


def test_saving_forwards_the_source_and_audits_it(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    body = {"base_url": "https://api.groq.com/openai/v1", "models": ["g1"], "structured_output": "json_schema"}

    response = _client().put("/api/v1/admin/research/sources/groq", json=body)

    assert response.status_code == 200
    assert (requests[0].method, requests[0].url.path) == ("PUT", "/sources/groq")
    assert json.loads(requests[0].content) == body
    [(_, envelope)] = bus.events
    assert envelope.event_type == "audit.admin.llm_source_saved"
    assert dict(envelope.metadata) == {"actor": "op", "target": "groq"}


def test_deleting_forwards_and_audits(bus: _RecordingBus, requests: list[httpx.Request]) -> None:
    response = _client().delete("/api/v1/admin/research/sources/groq")

    assert response.status_code == 200
    assert (requests[0].method, requests[0].url.path) == ("DELETE", "/sources/groq")
    assert bus.events[0][1].event_type == "audit.admin.llm_source_deleted"


def test_a_key_in_the_body_is_refused_before_it_leaves_the_gateway(
    bus: _RecordingBus, requests: list[httpx.Request]
) -> None:
    body = {"base_url": "https://api.groq.com/openai/v1", "models": ["g1"], "api_key": "sk-should-not-travel"}

    response = _client().put("/api/v1/admin/research/sources/groq", json=body)

    assert response.status_code == 422
    assert requests == []
    assert "sk-should-not-travel" not in response.text


@pytest.mark.parametrize("name", ["Groq", "a", "x" * 40, "gr_oq"])
def test_a_malformed_name_is_refused_before_it_is_forwarded(
    bus: _RecordingBus, requests: list[httpx.Request], name: str
) -> None:
    response = _client().put(
        f"/api/v1/admin/research/sources/{name}", json={"base_url": "http://h/v1", "models": ["m"]}
    )

    assert response.status_code == 422
    assert requests == []
