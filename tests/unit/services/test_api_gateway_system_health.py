"""API gateway ``/api/v1/system/health`` aggregation contract tests.

Downstream liveness endpoints registered by ``platform-observability``
report ``{"status": "ok"}``. The aggregator must count those as healthy;
treating only ``"healthy"`` as healthy pinned ``healthy_count`` to 0 and
made the endpoint report ``unhealthy`` while every service was fine.
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.query import init_query_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

HEALTH_PATH = "/api/v1/system/health"


RISK_ENGINE_URL = "http://risk-engine.test"


def _client(handler: object) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_query_routes(ServiceURLs(risk_engine=RISK_ENGINE_URL), http_client)
    return TestClient(app)


def test_all_services_reporting_ok_are_counted_healthy() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok", "service": "svc", "timestamp": "2026-08-02T00:00:00Z"})

    client = _client(handler)

    # Act
    body = client.get(HEALTH_PATH).json()

    # Assert
    assert body["status"] == "healthy"
    assert body["healthy_count"] == body["total_count"]
    assert body["healthy_count"] > 0


def test_legacy_healthy_literal_is_still_accepted() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "healthy"})

    client = _client(handler)

    # Act
    body = client.get(HEALTH_PATH).json()

    # Assert
    assert body["status"] == "healthy"
    assert body["healthy_count"] == body["total_count"]


def test_partial_outage_reports_degraded() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "risk-engine.test":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"status": "ok"})

    client = _client(handler)

    # Act
    body = client.get(HEALTH_PATH).json()

    # Assert
    assert body["status"] == "degraded"
    assert body["healthy_count"] == body["total_count"] - 1
    assert body["services"]["risk_engine"]["status"] == "unhealthy"


def test_total_outage_reports_unhealthy() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _client(handler)

    # Act
    body = client.get(HEALTH_PATH).json()

    # Assert
    assert body["status"] == "unhealthy"
    assert body["healthy_count"] == 0
