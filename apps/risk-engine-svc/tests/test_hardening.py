"""Service-hardening integration tests for risk-engine-svc.

The risk engine lifespan requires Redis + PostgreSQL + NATS which are
not available in unit tests. These tests create a stripped-down app
that wires the hardening layer and RBAC guards with mock state objects,
verifying that the auth and operational posture is correct without
requiring infrastructure.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_security import Role

# Import config FIRST to fully initialise platform_config before
# platform_observability (avoids the circular import).
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.routes import build_router
from service_hardening_utils import bearer, get_test_jwt_settings

from platform_observability.app_scaffold import apply_standard_hardening

# ---------------------------------------------------------------------------
# Minimal mock state for testing the route layer only
# ---------------------------------------------------------------------------


@dataclass
class MockRiskState:
    """Minimal stand-in for models.RiskState without SQLAlchemy."""

    environment: str = "paper"
    daily_pnl: float = 0.0
    daily_loss_count: int = 0
    peak_equity: float = 100_000.0
    current_drawdown_pct: float = 0.0
    open_position_count: int = 2
    gross_exposure: float = 50_000.0
    net_exposure: float = 30_000.0
    kill_switch_active: bool = False
    kill_switch_reason: str | None = None
    kill_switch_activated_at: Any = None
    maintenance_mode: bool = False
    global_risk_multiplier: float = 1.0
    disabled_symbols: list[str] = field(default_factory=list)
    updated_at: Any = None


class MockStateManager:
    """In-memory state manager that does not need Redis or PostgreSQL."""

    def __init__(self) -> None:
        self._states: dict[str, MockRiskState] = {}

    def _get_or_create(self, env: str) -> MockRiskState:
        if env not in self._states:
            self._states[env] = MockRiskState(environment=env)
        return self._states[env]

    async def get_state(self, environment: str) -> MockRiskState:
        return self._get_or_create(environment)

    async def activate_kill_switch(self, environment: str, reason: str, activated_by: str) -> None:
        s = self._get_or_create(environment)
        s.kill_switch_active = True
        s.kill_switch_reason = f"{reason} (by {activated_by})"

    async def deactivate_kill_switch(self, environment: str) -> None:
        s = self._get_or_create(environment)
        s.kill_switch_active = False
        s.kill_switch_reason = None

    async def set_maintenance_mode(self, environment: str, active: bool) -> None:
        s = self._get_or_create(environment)
        s.maintenance_mode = active

    async def set_global_risk_multiplier(self, environment: str, multiplier: float) -> None:
        s = self._get_or_create(environment)
        s.global_risk_multiplier = multiplier

    async def disable_symbol(self, environment: str, symbol: str) -> None:
        s = self._get_or_create(environment)
        if symbol not in s.disabled_symbols:
            s.disabled_symbols.append(symbol)

    async def enable_symbol(self, environment: str, symbol: str) -> None:
        s = self._get_or_create(environment)
        s.disabled_symbols = [x for x in s.disabled_symbols if x != symbol]

    async def reset_daily_counters(self, environment: str) -> None:
        s = self._get_or_create(environment)
        s.daily_pnl = 0.0
        s.daily_loss_count = 0


class MockRiskEngine:
    """Always approves — we only test the auth layer, not the engine logic."""

    def __init__(self, config: RiskEngineSettings) -> None:
        self._config = config

    async def evaluate(self, request: Any, state: Any, exchange_health: str = "healthy") -> Any:
        from platform_risk.contracts import RiskResponse

        return RiskResponse(verdict="approved")


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    jwt = get_test_jwt_settings()
    cfg = RiskEngineSettings(
        auth_required=True,
        rate_limit_requests=1000,
    )

    @asynccontextmanager
    async def _noop_lifespan(app: FastAPI):
        yield

    app = FastAPI(title="Test Risk Engine", lifespan=_noop_lifespan)

    # Wire mock objects onto app.state
    app.state.risk_engine = MockRiskEngine(cfg)
    app.state.state_manager = MockStateManager()
    app.state.risk_settings = cfg

    apply_standard_hardening(
        app,
        service_name="risk-engine-svc",
        version="0.1.0",
        rate_limit_requests=1000,
        rate_limit_window_seconds=60.0,
    )

    app.include_router(build_router(jwt_settings=jwt, auth_required=True, app=app))

    return TestClient(app)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_health_open(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


@pytest.mark.unit
def test_ready_open(client: TestClient) -> None:
    assert client.get("/ready").status_code == 200


@pytest.mark.unit
def test_evaluate_is_unauthenticated(client: TestClient) -> None:
    """The evaluate endpoint is intentionally open (service-to-service)."""
    resp = client.post(
        "/api/v1/risk/evaluate",
        json={
            "symbol": "BTCUSDT",
            "direction": "long",
            "strategy_id": "s1",
            "strategy_version": "v1",
            "quantity": "1.0",
            "notional_value": "65000.0",
            "environment": "paper",
            "trace_id": "test-trace-001",
        },
    )
    # Should NOT be 401 or 403 — evaluate has no auth guard
    assert resp.status_code not in (401, 403)
    body = resp.json()
    assert body["verdict"] == "approved"


@pytest.mark.unit
def test_state_without_token_is_401(client: TestClient) -> None:
    assert client.get("/api/v1/risk/state").status_code == 401


@pytest.mark.unit
def test_state_with_viewer_ok(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/risk/state",
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 200
    assert resp.json()["kill_switch_active"] is False


@pytest.mark.unit
def test_kill_switch_without_token_is_401(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/risk/kill-switch",
        json={"reason": "test", "activated_by": "test"},
    )
    assert resp.status_code == 401


@pytest.mark.unit
def test_kill_switch_with_analyst_is_403(client: TestClient) -> None:
    """ANALYST lacks ACTIVATE_KILL_SWITCH."""
    resp = client.post(
        "/api/v1/risk/kill-switch",
        json={"reason": "test", "activated_by": "analyst"},
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_kill_switch_with_operator_ok(client: TestClient) -> None:
    """OPERATOR has ACTIVATE_KILL_SWITCH."""
    resp = client.post(
        "/api/v1/risk/kill-switch",
        json={"reason": "emergency", "activated_by": "op"},
        headers=bearer(subject="op", roles=[Role.OPERATOR]),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "activated"


@pytest.mark.unit
def test_maintenance_with_viewer_is_403(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/risk/maintenance",
        json={"active": True},
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_maintenance_with_admin_ok(client: TestClient) -> None:
    """ADMIN has OVERRIDE_RISK."""
    resp = client.post(
        "/api/v1/risk/maintenance",
        json={"active": True},
        headers=bearer(subject="admin", roles=[Role.ADMIN]),
    )
    assert resp.status_code == 200


@pytest.mark.unit
def test_disable_symbol_with_operator_is_403(client: TestClient) -> None:
    """OPERATOR does NOT have OVERRIDE_RISK."""
    resp = client.post(
        "/api/v1/risk/disable-symbol",
        json={"symbol": "BTCUSDT"},
        headers=bearer(subject="op", roles=[Role.OPERATOR]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_disable_symbol_with_admin_ok(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/risk/disable-symbol",
        json={"symbol": "BTCUSDT"},
        headers=bearer(subject="admin", roles=[Role.ADMIN]),
    )
    assert resp.status_code == 200


@pytest.mark.unit
def test_correlation_header_is_echoed(client: TestClient) -> None:
    resp = client.get("/health", headers={"X-Correlation-ID": "test-corr-risk"})
    assert resp.headers.get("X-Correlation-ID") == "test-corr-risk"


# ---------------------------------------------------------------------------
# Contract-level validation on /evaluate
#
# Context: the risk-rejection drill surfaced that a payload with
# ``notional_value="-100"`` was returning HTTP 200 with verdict ``approved``
# — every "is it too LARGE" check in ``checks.py`` passed trivially for a
# negative value. The correct fail-closed path is to reject economically
# impossible payloads at the Pydantic layer before the engine sees them.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_evaluate_rejects_negative_notional_with_422(client: TestClient) -> None:
    """A negative ``notional_value`` must be a 422, NEVER a 200-approved."""
    resp = client.post(
        "/api/v1/risk/evaluate",
        json={
            "symbol": "BTCUSDT",
            "direction": "long",
            "strategy_id": "s1",
            "strategy_version": "v1",
            "quantity": "0.001",
            "notional_value": "-100",
            "environment": "paper",
            "trace_id": "test-neg-notional-001",
        },
    )
    assert resp.status_code == 422, f"expected 422 on negative notional, got {resp.status_code}: {resp.text}"


@pytest.mark.unit
def test_evaluate_rejects_zero_quantity_with_422(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/risk/evaluate",
        json={
            "symbol": "BTCUSDT",
            "direction": "long",
            "strategy_id": "s1",
            "strategy_version": "v1",
            "quantity": "0",
            "notional_value": "100",
            "environment": "paper",
            "trace_id": "test-zero-qty-001",
        },
    )
    assert resp.status_code == 422


@pytest.mark.unit
def test_evaluate_rejects_unknown_direction_with_422(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/risk/evaluate",
        json={
            "symbol": "BTCUSDT",
            "direction": "sideways",
            "strategy_id": "s1",
            "strategy_version": "v1",
            "quantity": "0.001",
            "notional_value": "100",
            "environment": "paper",
            "trace_id": "test-bad-dir-001",
        },
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Kill-switch attribution: a service acting for an operator records both
# ---------------------------------------------------------------------------


def _kill_switch_reason(client: TestClient) -> str | None:
    return client.app.state.state_manager._states["paper"].kill_switch_reason  # type: ignore[attr-defined]


@pytest.mark.unit
def test_kill_switch_records_the_operator_a_service_acts_for(client: TestClient) -> None:
    """The gateway's token names the gateway; the body names the operator it acts for."""
    resp = client.post(
        "/api/v1/risk/kill-switch",
        json={"reason": "exchange outage", "activated_by": "alice"},
        headers=bearer(subject="api-gateway", roles=[Role.OPERATOR]),
    )
    assert resp.status_code == 200
    assert _kill_switch_reason(client) == "exchange outage (by alice via api-gateway)"


@pytest.mark.unit
def test_kill_switch_by_the_token_holder_itself_names_it_once(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/risk/kill-switch",
        json={"reason": "emergency", "activated_by": "op"},
        headers=bearer(subject="op", roles=[Role.OPERATOR]),
    )
    assert resp.status_code == 200
    assert _kill_switch_reason(client) == "emergency (by op)"


@pytest.mark.unit
def test_kill_switch_release_records_the_operator_a_service_acts_for(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import risk_engine_svc.routes as routes

    broadcasts: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        broadcasts.append(kwargs)

    monkeypatch.setattr(routes, "_broadcast_kill_switch", _capture)

    resp = client.delete(
        "/api/v1/risk/kill-switch",
        params={"environment": "paper", "released_by": "alice"},
        headers=bearer(subject="api-gateway", roles=[Role.OPERATOR]),
    )

    assert resp.status_code == 200
    assert broadcasts == [{"engaged": False, "environment": "paper", "reason": "", "actor": "alice via api-gateway"}]
