"""API gateway ``/api/v1/admin/status``: the same service set as ``/system/health``.

It kept its own hand-written list of six services, so promotion, audit,
notification and the rest were never reported there; and it spread each reply's
``"status": "ok"`` over its own ``"healthy"``, so a fully healthy platform read
as degraded.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from api_gateway.routes.admin import get_platform_status, init_admin_routes
from api_gateway.service_urls import ServiceURLs

pytestmark = pytest.mark.unit


def _status(handler: object) -> dict[str, object]:
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    init_admin_routes(ServiceURLs(), http_client)
    return asyncio.run(get_platform_status()).model_dump()


def test_status_covers_every_configured_service() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok", "version": "0.1.0"})

    # Act
    body = _status(handler)

    # Assert
    assert set(body["details"]["services"]) == set(ServiceURLs.model_fields)
    assert body["status"] == "healthy"
    assert {s["status"] for s in body["details"]["services"].values()} == {"healthy"}


def test_one_unreachable_service_degrades_the_status() -> None:
    # Arrange
    notification = ServiceURLs().notification

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith(notification):
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"status": "ok"})

    # Act
    body = _status(handler)

    # Assert
    assert body["status"] == "degraded"
    assert body["details"]["services"]["notification"]["status"] == "unhealthy"
