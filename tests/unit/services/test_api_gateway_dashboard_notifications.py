"""API gateway ``/api/v1/dashboard/notifications`` contract tests.

The alerts page renders notification-svc's feed (Alertmanager alerts and
operator events, newest first). A failing read yields an ``{"error": ...}``
slot instead of failing the response.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

PATH = "/api/v1/dashboard/notifications"
NOTIFICATION_URL = "http://notification.test"
FEED = {"items": [{"id": "ev-1", "severity": "critical"}], "limit": 200}


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(notification=NOTIFICATION_URL), http_client)
    return TestClient(app)


def test_notifications_relays_the_feed() -> None:
    # Arrange
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=FEED)

    # Act
    resp = _client(handler).get(PATH)

    # Assert
    assert resp.status_code == 200
    assert resp.json()["notifications"] == FEED
    assert [(u.host, u.path) for u in seen] == [("notification.test", "/api/v1/notifications")]
    assert int(seen[0].params["limit"]) > 0


def test_a_failing_feed_becomes_an_error_slot() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "down"})

    # Act
    resp = _client(handler).get(PATH)

    # Assert
    assert resp.status_code == 200
    assert "error" in resp.json()["notifications"]
