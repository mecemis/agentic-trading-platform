"""API gateway ``/api/v1/dashboard/audit`` contract tests.

The Admin page's audit tab reads the newest audit-svc events through this
route. A failing audit-svc yields an ``{"error": ...}`` object in the
``events`` slot instead of failing the response.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

AUDIT_PATH = "/api/v1/dashboard/audit"
AUDIT_URL = "http://audit.test"

PAGE = {
    "items": [{"event_id": "e1", "event_type": "audit.admin.risk_multiplier_set", "actor": "operator"}],
    "total": 1,
    "limit": 100,
    "offset": 0,
}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(audit=AUDIT_URL), http_client)
    return TestClient(app)


def _serve(seen: list[httpx.URL]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if request.url.host == "audit.test" and request.url.path == "/api/v1/audit/events":
            return httpx.Response(200, json=PAGE)
        return httpx.Response(404, json={"detail": "unexpected"})

    return handler


def test_audit_returns_the_newest_events() -> None:
    # Arrange
    seen: list[httpx.URL] = []
    client = _client(_serve(seen))

    # Act
    resp = client.get(AUDIT_PATH)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["events"] == PAGE
    assert seen[0].params["limit"] == "100"
    assert seen[0].params["offset"] == "0"
    assert "event_type" not in seen[0].params


def test_audit_forwards_paging_and_event_type() -> None:
    seen: list[httpx.URL] = []
    client = _client(_serve(seen))

    resp = client.get(AUDIT_PATH, params={"limit": 25, "offset": 50, "event_type": "audit.admin.kill_switch_activated"})

    assert resp.status_code == 200
    assert seen[0].params["limit"] == "25"
    assert seen[0].params["offset"] == "50"
    assert seen[0].params["event_type"] == "audit.admin.kill_switch_activated"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_audit_rejects_out_of_range_paging(params: dict[str, int]) -> None:
    client = _client(_serve([]))

    assert client.get(AUDIT_PATH, params=params).status_code == 422


def test_audit_unreachable_becomes_an_error_slot() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _client(handler)

    resp = client.get(AUDIT_PATH)

    assert resp.status_code == 200
    assert "error" in resp.json()["events"]
