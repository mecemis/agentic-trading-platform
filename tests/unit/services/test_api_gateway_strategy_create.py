"""API gateway: a user creates a strategy from a family template, audited.

The gateway checks the parameters against the template before anything
reaches the registry, fills in the bounds and regimes from the template, and
creates the strategy at ``proposed`` only: no stage is set from here.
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
from platform_strategies.families import FAMILY_TEMPLATES, parameter_bounds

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
    monkeypatch.setattr(strategies, "get_nats", lambda: recording)
    return recording


def _wire(status: int = 201, body: dict[str, Any] | None = None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        sent = json.loads(request.content) if request.content else {}
        return httpx.Response(status, json=body if body is not None else {**sent, "current_stage": "proposed"})

    strategies.init_strategy_routes(
        ServiceURLs(), httpx.AsyncClient(transport=httpx.MockTransport(handler)), operator_name="op"
    )
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(strategies.router)
    return TestClient(app)


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "strategy_id": "my-momentum-v1",
        "name": "My momentum",
        "family": "momentum",
        "parameters": FAMILY_TEMPLATES["momentum"].defaults(),
        "symbol": "ETH-USDT",
        "interval": "4h",
    }
    return {**body, **overrides}


def test_templates_are_listed_for_the_form() -> None:
    _wire()
    response = _client().get("/api/v1/strategies/templates")

    assert response.status_code == 200
    body = response.json()
    assert {t["family"] for t in body["templates"]} == set(FAMILY_TEMPLATES)
    assert "1h" in body["intervals"]


def test_creating_fills_the_template_and_audits(bus: _RecordingBus) -> None:
    seen = _wire()
    response = _client().post("/api/v1/strategies", json=_body())

    assert response.status_code == 201
    [request] = seen
    assert (request.method, request.url.path) == ("POST", "/api/v1/strategies/")
    sent = json.loads(request.content)
    assert sent["parameter_bounds"] == parameter_bounds("momentum")
    assert sent["regime_compatibility"] == list(FAMILY_TEMPLATES["momentum"].regimes)
    assert sent["symbols"] == ["ETH-USDT"]
    assert sent["intervals"] == ["4h"]
    assert sent["created_by"] == "op"
    assert "current_stage" not in sent
    [(subject, envelope)] = bus.events
    assert subject == "audit.admin.strategy_created"
    assert dict(envelope.metadata) == {"actor": "op", "target": "my-momentum-v1"}


def test_out_of_bounds_parameters_never_reach_the_registry(bus: _RecordingBus) -> None:
    seen = _wire()
    params = {**FAMILY_TEMPLATES["momentum"].defaults(), "rsi_upper": 99}
    response = _client().post("/api/v1/strategies", json=_body(parameters=params))

    assert response.status_code == 422
    assert seen == []
    assert any(e.startswith("rsi_upper:") for e in response.json()["detail"]["errors"])
    assert bus.events == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"family": "pairs_trading"},
        {"strategy_id": "Bad Id"},
        {"symbol": "eth/usdt"},
        {"interval": "2h"},
        {"max_allocation_pct": 80},
        {"current_stage": "approved"},
    ],
)
def test_malformed_requests_are_refused_before_forwarding(bus: _RecordingBus, overrides: dict[str, Any]) -> None:
    seen = _wire()
    response = _client().post("/api/v1/strategies", json=_body(**overrides))

    assert response.status_code == 422
    assert seen == []


def test_a_duplicate_id_surfaces_as_conflict(bus: _RecordingBus) -> None:
    _wire(status=409, body={"detail": "Strategy 'my-momentum-v1' already exists"})
    response = _client().post("/api/v1/strategies", json=_body())

    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]
    assert bus.events == []


RULES = {
    "entry_long": {
        "mode": "all",
        "conditions": [{"left": {"indicator": "rsi", "period": 14}, "op": "<", "right": {"value": 25}}],
    },
    "stop": {"kind": "pct", "value": 0.03},
}


def _rules_body(**overrides: Any) -> dict[str, Any]:
    rules = {
        "strategy_id": "rsi-dip-v1",
        "name": "RSI dip",
        "family": "rules",
        "parameters": RULES,
        "description": "buy BTC when RSI(14) drops under 25, stop 3%",
    }
    return _body(**{**rules, **overrides})


def test_a_rules_strategy_is_validated_by_its_own_checker(bus: _RecordingBus) -> None:
    seen = _wire()
    bad = {**RULES, "stop": {"kind": "pct", "value": 0.9}}

    refused = _client().post("/api/v1/strategies", json=_rules_body(parameters=bad))
    created = _client().post("/api/v1/strategies", json=_rules_body(drafted_by="claude-cli/sonnet"))

    assert refused.status_code == 422
    assert any(e.startswith("stop: ") for e in refused.json()["detail"]["errors"])
    assert created.status_code == 201
    [request] = seen
    sent = json.loads(request.content)
    assert sent["family"] == "rules"
    assert sent["parameters"] == RULES
    assert sent["created_by"] == "llm-draft:claude-cli/sonnet"
    assert sent["description"] == "buy BTC when RSI(14) drops under 25, stop 3%"
    assert sent["regime_compatibility"]  # an empty list would match no regime


def test_a_rules_strategy_needs_the_description_it_was_drafted_from(bus: _RecordingBus) -> None:
    seen = _wire()

    response = _client().post("/api/v1/strategies", json={**_rules_body(), "description": None})

    assert response.status_code == 422
    assert seen == []


def test_drafted_by_is_kept_to_a_backend_and_model_name(bus: _RecordingBus) -> None:
    _wire()

    response = _client().post("/api/v1/strategies", json=_rules_body(drafted_by="Robert'); DROP"))

    assert response.status_code == 422


def test_only_a_rules_strategy_can_be_marked_as_drafted(bus: _RecordingBus) -> None:
    seen = _wire()

    response = _client().post("/api/v1/strategies", json=_body(drafted_by="claude-cli/sonnet"))

    assert response.status_code == 422
    assert seen == []


def test_the_whole_description_a_draft_came_from_is_kept(bus: _RecordingBus) -> None:
    seen = _wire()
    text = "buy BTC when RSI(14) drops under 25 " * 50  # 1800 characters, within the draft limit

    response = _client().post("/api/v1/strategies", json=_rules_body(description=text))

    assert response.status_code == 201
    assert json.loads(seen[0].content)["description"] == text


def test_the_draft_marker_fits_the_registrys_created_by(bus: _RecordingBus) -> None:
    _wire()

    too_long = _client().post("/api/v1/strategies", json=_rules_body(drafted_by="a" * 101))
    longest = _client().post("/api/v1/strategies", json=_rules_body(drafted_by="a" * 100))

    assert too_long.status_code == 422
    assert longest.status_code == 201  # "llm-draft:" + 100 fits the registry's 128 characters
