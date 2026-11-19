"""Service-hardening integration tests for paper-execution-svc.

These tests avoid the full service lifespan (DB + NATS) by constructing
a minimal FastAPI app that only wires the router + standard hardening.
The auth layer runs before any route body, so 401/403 assertions can be
verified without a database. Idempotency + retry behaviour is covered
separately as unit tests against the service object.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from paper_execution_svc.config import PaperExecutionSettings
from paper_execution_svc.routes import build_router
from paper_execution_svc.service import PaperExecutionService
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings

from platform_observability.app_scaffold import apply_standard_hardening


@pytest.fixture()
def client() -> TestClient:
    """Minimal app: hardening + router only (no DB/NATS lifespan)."""
    cfg = PaperExecutionSettings(
        auth_required=True,
        rate_limit_requests=1000,
    )
    app = FastAPI(title="paper-execution-svc-test")
    apply_standard_hardening(
        app,
        service_name="paper-execution-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )
    app.include_router(build_router(jwt_settings=get_test_jwt_settings(), auth_required=True))
    # Suppress server-side exceptions so auth tests can assert on the
    # response code when the route body hits an uninitialised DB.
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Health / auth gate tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_health_open(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


@pytest.mark.unit
def test_ready_open(client: TestClient) -> None:
    assert client.get("/ready").status_code == 200


@pytest.mark.unit
def test_balance_without_token_is_401(client: TestClient) -> None:
    assert client.get("/api/v1/paper/balance").status_code == 401


@pytest.mark.unit
def test_reset_without_token_is_401(client: TestClient) -> None:
    assert client.post("/api/v1/paper/reset").status_code == 401


@pytest.mark.unit
def test_reset_with_viewer_is_403(client: TestClient) -> None:
    """VIEWER lacks OVERRIDE_RISK."""
    resp = client.post(
        "/api/v1/paper/reset",
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_reset_with_operator_passes_auth(client: TestClient) -> None:
    """OPERATOR does NOT have OVERRIDE_RISK — only ADMIN does.

    This documents the scope ladder: reset requires the same privilege
    as a live risk override, which is ADMIN-only.
    """
    resp = client.post(
        "/api/v1/paper/reset",
        headers=bearer(subject="op", roles=[Role.OPERATOR]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_reset_with_admin_passes_auth(client: TestClient) -> None:
    """ADMIN has OVERRIDE_RISK — auth accepts; body may still fail on DB."""
    resp = client.post(
        "/api/v1/paper/reset",
        headers=bearer(subject="admin", roles=[Role.ADMIN]),
    )
    assert resp.status_code not in (401, 403)


# ---------------------------------------------------------------------------
# Idempotency unit tests against PaperExecutionService
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_intent_idempotency_store_deduplicates() -> None:
    """Same intent_id must only reserve once within TTL."""
    cfg = PaperExecutionSettings(auth_required=False)
    svc = PaperExecutionService(cfg)

    first = await svc._idempotency.reserve("intent:abc", ttl_seconds=cfg.intent_idempotency_ttl_seconds)
    second = await svc._idempotency.reserve("intent:abc", ttl_seconds=cfg.intent_idempotency_ttl_seconds)
    assert first is True
    assert second is False


@pytest.mark.unit
async def test_publish_with_retry_invokes_bus_publish() -> None:
    """_publish_with_retry must delegate to bus.publish."""
    cfg = PaperExecutionSettings(auth_required=False)
    svc = PaperExecutionService(cfg)

    bus = AsyncMock()
    bus.publish = AsyncMock()

    await svc._publish_with_retry(
        bus,
        "signals.paper.order.created",
        {"foo": "bar"},
        event_name="order.created",
    )
    bus.publish.assert_awaited_once_with("signals.paper.order.created", {"foo": "bar"})


@pytest.mark.unit
async def test_publish_with_retry_retries_on_failure() -> None:
    """Retry policy must retry transient failures before succeeding."""
    cfg = PaperExecutionSettings(auth_required=False)
    svc = PaperExecutionService(cfg)

    call_count = {"n": 0}

    async def flaky_publish(subject, envelope):  # noqa: ARG001
        call_count["n"] += 1
        if call_count["n"] < 2:
            raise RuntimeError("transient nats error")

    bus = AsyncMock()
    bus.publish = AsyncMock(side_effect=flaky_publish)

    await svc._publish_with_retry(
        bus,
        "signals.paper.order.created",
        {"foo": "bar"},
        event_name="order.created",
    )
    assert call_count["n"] == 2
