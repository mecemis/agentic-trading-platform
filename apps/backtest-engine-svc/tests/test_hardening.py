"""Service-hardening integration tests for backtest-engine-svc."""

from __future__ import annotations

import pytest
from backtest_engine_svc.config import BacktestEngineSettings
from backtest_engine_svc.main import create_app
from fastapi.testclient import TestClient
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings


@pytest.fixture()
def client() -> TestClient:
    settings = BacktestEngineSettings(
        auth_required=True,
        rate_limit_requests=1000,
    )
    app = create_app(settings=settings, jwt_settings=get_test_jwt_settings())
    return TestClient(app)


@pytest.mark.unit
def test_health_open(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


@pytest.mark.unit
def test_ready_open(client: TestClient) -> None:
    assert client.get("/ready").status_code == 200


@pytest.mark.unit
def test_run_without_token_is_401(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_family": "ma_crossover",
            "symbol": "BTCUSDT",
            "candles": [{"timestamp": "t", "open": 1, "high": 1, "low": 1, "close": 1}] * 10,
        },
    )
    assert resp.status_code == 401


@pytest.mark.unit
def test_run_with_viewer_is_403(client: TestClient) -> None:
    """VIEWER lacks PROPOSE_STRATEGY so must be forbidden."""
    resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_family": "ma_crossover",
            "symbol": "BTCUSDT",
            "candles": [{"timestamp": "t", "open": 1, "high": 1, "low": 1, "close": 1}] * 10,
        },
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_run_with_analyst_passes_auth(client: TestClient) -> None:
    """ANALYST has PROPOSE_STRATEGY — auth layer accepts.

    The request payload is intentionally malformed at the business
    layer (bad candles) so we accept 400 *or* 200 — what we're
    asserting is that we didn't get bounced by auth.
    """
    resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_family": "ma_crossover",
            "symbol": "BTCUSDT",
            "candles": [{"timestamp": f"t{i}", "open": 1, "high": 1, "low": 1, "close": 1} for i in range(10)],
        },
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code not in (401, 403)
