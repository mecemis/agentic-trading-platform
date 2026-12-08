"""``GET /api/v1/risk/limits``: the thresholds the gate applies right now.

The dashboard shows limit utilisation. Rather than re-deriving thresholds
(and drifting from the checks), the route runs the state-level checks with
the effective settings, so what the page shows is what the gate enforces.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_security import Role
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.routes import build_router
from service_hardening_utils import bearer, get_test_jwt_settings

pytestmark = pytest.mark.unit

LIMITS_PATH = "/api/v1/risk/limits"


@dataclass
class _State:
    environment: str = "paper"
    daily_pnl: float = 0.0
    current_drawdown_pct: float = 0.0
    peak_equity: float = 100_000.0
    open_position_count: int = 2
    global_risk_multiplier: float = 1.0


class MockStateManager:
    def __init__(self) -> None:
        self._states: dict[str, _State] = {}

    def _get_or_create(self, env: str) -> _State:
        return self._states.setdefault(env, _State(environment=env))

    async def get_state(self, environment: str) -> _State:
        return self._get_or_create(environment)


@pytest.fixture()
def state_manager() -> MockStateManager:
    return MockStateManager()


@pytest.fixture()
def client(state_manager: MockStateManager) -> TestClient:
    cfg = RiskEngineSettings(auth_required=True, max_drawdown_pct=15.0, max_concurrent_positions=20)

    @asynccontextmanager
    async def _noop_lifespan(app: FastAPI):  # noqa: ANN202
        yield

    app = FastAPI(lifespan=_noop_lifespan)
    app.state.state_manager = state_manager
    app.state.risk_settings = cfg
    app.include_router(build_router(jwt_settings=get_test_jwt_settings(), auth_required=True, app=app))
    return TestClient(app)


def _checks(body: dict) -> dict[str, dict]:
    return {c["check_name"]: c for c in body["checks"]}


def test_limits_require_a_token(client: TestClient) -> None:
    assert client.get(LIMITS_PATH).status_code == 401


def test_limits_report_the_state_level_checks(client: TestClient) -> None:
    resp = client.get(LIMITS_PATH, headers=bearer(subject="api-gateway", roles=[Role.GATEWAY]))

    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "paper"
    assert body["global_risk_multiplier"] == pytest.approx(1.0)
    checks = _checks(body)
    assert set(checks) == {"max_daily_loss", "max_drawdown", "max_concurrent_positions"}
    assert checks["max_drawdown"]["threshold_value"] == pytest.approx(15.0)
    assert checks["max_concurrent_positions"]["current_value"] == pytest.approx(2.0)
    assert checks["max_concurrent_positions"]["threshold_value"] == pytest.approx(20.0)
    assert all(c["passed"] for c in checks.values())


def test_limits_apply_the_operator_multiplier(client: TestClient, state_manager: MockStateManager) -> None:
    headers = bearer(subject="api-gateway", roles=[Role.GATEWAY])
    state_manager._get_or_create("shadow").global_risk_multiplier = 0.5

    body = client.get(LIMITS_PATH, params={"environment": "shadow"}, headers=headers).json()

    assert body["environment"] == "shadow"
    assert body["global_risk_multiplier"] == pytest.approx(0.5)
    assert _checks(body)["max_drawdown"]["threshold_value"] == pytest.approx(7.5)


def test_limits_report_the_configured_parameters(client: TestClient) -> None:
    """The operator sees the configured envelope, before the multiplier scales it."""
    body = client.get(LIMITS_PATH, headers=bearer(subject="api-gateway", roles=[Role.GATEWAY])).json()

    params = body["parameters"]
    defaults = RiskEngineSettings()
    assert params == {
        "max_position_pct": defaults.max_position_pct,
        "max_notional": defaults.max_notional,
        "max_daily_loss_pct": defaults.max_daily_loss_pct,
        "max_drawdown_pct": 15.0,
        "max_concurrent_positions": 20,
        "max_gross_exposure_pct": defaults.max_gross_exposure_pct,
        "max_net_exposure_pct": defaults.max_net_exposure_pct,
        "stale_data_threshold_s": defaults.stale_data_threshold_s,
        "max_per_symbol_leverage_default": defaults.max_per_symbol_leverage_default,
        "max_portfolio_aggregate_leverage": defaults.max_portfolio_aggregate_leverage,
    }
