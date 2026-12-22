"""A paper reset clears the risk engine's book and keeps every operator stop.

Without it the risk engine remembers the old book after the account is
reset: a peak of 107,996 against a fresh 100,000 reads as a 7.4 % drawdown and
sizes every percentage limit against money that no longer exists.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_security import Role
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.routes import build_router
from risk_engine_svc.state import _default_state, apply_book_reset
from service_hardening_utils import bearer, get_test_jwt_settings

pytestmark = pytest.mark.unit

RESET_PATH = "/api/v1/risk/state/reset"


def test_reset_book_zeroes_the_book_and_keeps_the_stops() -> None:
    state = _default_state("paper")
    state.peak_equity = 107_996.0
    state.current_drawdown_pct = 7.4
    state.daily_pnl = Decimal("-50")
    state.daily_loss_count = 3
    state.open_position_count = 2
    state.gross_exposure = 20_000.0
    state.net_exposure = -5_000.0
    state.kill_switch_active = True
    state.kill_switch_reason = "operator"
    state.maintenance_mode = True
    state.disabled_symbols = ["SOL-USDT"]
    state.global_risk_multiplier = 0.5

    apply_book_reset(state, 100_000.0)

    assert float(state.peak_equity) == 100_000.0
    assert state.current_drawdown_pct == 0.0
    assert state.daily_pnl == Decimal("0")
    assert (state.daily_loss_count, state.open_position_count) == (0, 0)
    assert (float(state.gross_exposure), float(state.net_exposure)) == (0.0, 0.0)
    assert (state.kill_switch_active, state.kill_switch_reason) == (True, "operator")
    assert state.maintenance_mode is True
    assert state.disabled_symbols == ["SOL-USDT"]
    assert state.global_risk_multiplier == 0.5


class _Manager:
    def __init__(self) -> None:
        self.resets: list[tuple[str, float]] = []

    async def reset_book(self, environment: str, equity: float) -> None:
        self.resets.append((environment, equity))


@pytest.fixture()
def manager() -> _Manager:
    return _Manager()


@pytest.fixture()
def client(manager: _Manager) -> TestClient:
    @asynccontextmanager
    async def _noop_lifespan(app: FastAPI):  # noqa: ANN202
        yield

    app = FastAPI(lifespan=_noop_lifespan)
    app.state.state_manager = manager
    app.state.risk_settings = RiskEngineSettings(auth_required=True)
    app.include_router(build_router(jwt_settings=get_test_jwt_settings(), auth_required=True, app=app))
    return TestClient(app)


def _gateway() -> dict[str, str]:
    return bearer(subject="api-gateway", roles=[Role.GATEWAY])


def test_reset_route_resets_the_book_at_the_given_equity(client: TestClient, manager: _Manager) -> None:
    resp = client.post(RESET_PATH, json={"environment": "paper", "equity": 100_000}, headers=_gateway())

    assert resp.status_code == 200
    assert resp.json() == {"status": "reset", "environment": "paper", "peak_equity": 100_000.0}
    assert manager.resets == [("paper", 100_000.0)]


def test_reset_route_refuses_a_non_positive_equity(client: TestClient, manager: _Manager) -> None:
    resp = client.post(RESET_PATH, json={"environment": "paper", "equity": 0}, headers=_gateway())

    assert resp.status_code == 422
    assert manager.resets == []


def test_reset_route_requires_a_token(client: TestClient) -> None:
    assert client.post(RESET_PATH, json={"environment": "paper", "equity": 100_000}).status_code == 401
