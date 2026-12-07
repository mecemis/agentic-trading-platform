"""API gateway ``/api/v1/dashboard/risk`` aggregation contract tests.

The risk page renders the live risk state, the thresholds the gate applies
now (risk-engine ``/limits``) and recent risk decisions (audit-svc records of
``risk.evaluation.completed``). A failing part yields an ``{"error": ...}``
object in its slot instead of failing the response.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

RISK_PATH = "/api/v1/dashboard/risk"
RISK_URL = "http://risk.test"
AUDIT_URL = "http://audit.test"

STATE = {"environment": "paper", "kill_switch_active": False, "global_risk_multiplier": 1.0}
LIMITS = {"environment": "paper", "global_risk_multiplier": 1.0, "checks": []}
EVALUATIONS = {"items": [{"event_id": "e1", "payload": {"verdict": "approved"}}], "total": 1, "limit": 50, "offset": 0}

RESPONSES = {
    "/api/v1/risk/state": STATE,
    "/api/v1/risk/limits": LIMITS,
    "/api/v1/audit/events": EVALUATIONS,
}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(risk_engine=RISK_URL, audit=AUDIT_URL), http_client)
    return TestClient(app)


def test_risk_aggregates_state_limits_and_recent_decisions() -> None:
    # Arrange
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=RESPONSES[request.url.path])

    client = _client(handler)

    # Act
    resp = client.get(RISK_PATH, params={"environment": "shadow"})

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "shadow"
    assert body["state"] == STATE
    assert body["limits"] == LIMITS
    assert body["evaluations"] == EVALUATIONS
    assert all(u.params["environment"] == "shadow" for u in seen)
    audit_call = next(u for u in seen if u.host == "audit.test")
    assert audit_call.params["event_type"] == "risk.evaluation.completed"
    assert int(audit_call.params["limit"]) > 0


def test_failing_part_is_an_error_slot_not_a_failed_response() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "audit.test":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json=RESPONSES[request.url.path])

    client = _client(handler)

    # Act
    resp = client.get(RISK_PATH)

    # Assert
    assert resp.status_code == 200
    assert "error" in resp.json()["evaluations"]
    assert resp.json()["state"] == STATE


def test_environment_is_validated_before_any_downstream_call() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json={})

    resp = _client(handler).get(RISK_PATH, params={"environment": "live"})

    assert resp.status_code == 422
    assert seen == []
