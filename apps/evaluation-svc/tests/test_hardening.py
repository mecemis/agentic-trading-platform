"""Service-hardening integration tests for evaluation-svc.

Verifies the standard production posture is wired end-to-end:
correlation middleware, health endpoints, rate-limit middleware, and
RBAC-bound routes.
"""

from __future__ import annotations

import pytest
from evaluation_svc.config import EvaluationSettings
from evaluation_svc.main import create_app
from fastapi.testclient import TestClient
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings


@pytest.fixture()
def client() -> TestClient:
    settings = EvaluationSettings(
        auth_required=True,
        rate_limit_requests=1000,  # loose in tests
    )
    app = create_app(settings=settings, jwt_settings=get_test_jwt_settings())
    return TestClient(app)


_SAMPLE_TRADE = {
    "symbol": "BTCUSDT",
    "direction": "long",
    "entry_price": 100.0,
    "exit_price": 110.0,
    "quantity": 1.0,
    "pnl": 10.0,
    "fee": 0.1,
    "slippage_bps": 1.0,
    "entry_at": "2025-01-01T00:00:00+00:00",
    "exit_at": "2025-01-01T01:00:00+00:00",
    "exit_reason": "take_profit",
}


@pytest.mark.unit
def test_health_endpoint_unauthenticated(client: TestClient) -> None:
    """Health must be open — probes never carry tokens."""
    resp = client.get("/health")
    assert resp.status_code == 200


@pytest.mark.unit
def test_ready_endpoint_unauthenticated(client: TestClient) -> None:
    resp = client.get("/ready")
    assert resp.status_code == 200


@pytest.mark.unit
def test_startup_endpoint_unauthenticated(client: TestClient) -> None:
    resp = client.get("/startup")
    assert resp.status_code == 200


@pytest.mark.unit
def test_evaluate_without_token_is_401(client: TestClient) -> None:
    """Unauthenticated callers cannot evaluate."""
    resp = client.post(
        "/api/v1/evaluation/evaluate",
        json={"trades": [_SAMPLE_TRADE]},
    )
    assert resp.status_code == 401


@pytest.mark.unit
def test_evaluate_with_viewer_ok(client: TestClient) -> None:
    """VIEWER has READ_STRATEGIES, so evaluate must succeed."""
    resp = client.post(
        "/api/v1/evaluation/evaluate",
        json={"trades": [_SAMPLE_TRADE]},
        headers=bearer(subject="viewer-1", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_trades"] == 1


@pytest.mark.unit
def test_correlation_header_is_echoed(client: TestClient) -> None:
    """CorrelationIdMiddleware must pass the header through."""
    resp = client.get("/health", headers={"X-Correlation-ID": "test-corr-xyz"})
    assert resp.status_code == 200
    assert resp.headers.get("X-Correlation-ID") == "test-corr-xyz"
