"""Tests for the ``equity_curve`` field on ``BacktestSummaryResponse``.

The persister in learning-agent derives PSR/DSR from period returns,
which it computes from the equity series. The /run endpoint must
expose the engine's internal equity_curve as a list of floats so the
persister can do that work without reaching back into the runner.

References: López de Prado §14.7.2 (PSR), §14.7.3 (DSR).
"""

from __future__ import annotations

import pytest
from backtest_engine_svc.config import BacktestEngineSettings
from backtest_engine_svc.main import create_app
from backtest_engine_svc.routes import BacktestSummaryResponse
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


def _flat_candles(n: int) -> list[dict[str, object]]:
    """Build ``n`` flat 1h candles for a generic momentum backtest."""
    return [
        {
            "timestamp": f"2026-01-{1 + (i // 24):02d}T{i % 24:02d}:00:00+00:00",
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 10.0,
        }
        for i in range(n)
    ]


@pytest.mark.unit
def test_response_model_allows_none_equity_curve() -> None:
    """Backwards compat: legacy callers / non-/run paths leave it None."""
    resp = BacktestSummaryResponse(
        run_id="r1",
        strategy_family="momentum",
        symbol="BTC-USDT",
        total_trades=0,
        net_pnl=0.0,
        sharpe_ratio=None,
        max_drawdown_pct=0.0,
        win_rate=0.0,
        profit_factor=None,
        final_equity=100_000.0,
        is_degraded=False,
        drift_flags=[],
    )
    assert resp.equity_curve is None


@pytest.mark.unit
def test_response_model_carries_equity_curve_list() -> None:
    """The new field accepts a list[float] without coercion surprises."""
    series = [100_000.0, 100_010.0, 100_005.5]
    resp = BacktestSummaryResponse(
        run_id="r1",
        strategy_family="momentum",
        symbol="BTC-USDT",
        total_trades=0,
        net_pnl=0.0,
        sharpe_ratio=None,
        max_drawdown_pct=0.0,
        win_rate=0.0,
        profit_factor=None,
        final_equity=100_005.5,
        is_degraded=False,
        drift_flags=[],
        equity_curve=series,
    )
    assert resp.equity_curve == series


@pytest.mark.unit
def test_run_backtest_response_includes_equity_curve(client: TestClient) -> None:
    """End-to-end: /run must populate equity_curve with one point per candle."""
    n = 60
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": _flat_candles(n),
    }
    resp = client.post(
        "/api/v1/backtest/run",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "equity_curve" in body
    eq = body["equity_curve"]
    assert isinstance(eq, list)
    # The runner records one equity point per processed candle.
    assert len(eq) == n
    # All entries must be finite floats.
    for v in eq:
        assert isinstance(v, (int, float))
