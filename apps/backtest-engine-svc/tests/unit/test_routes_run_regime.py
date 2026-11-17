"""Tests for regime-filter validation on the /run endpoint
(Tier 1 — PR #53).

The runner-level regime gating + per-family simulator regime_filter
are tested in their own modules. These tests cover the HTTP boundary:
the /run endpoint must reject malformed regime args with 400-class
errors and accept well-formed regime args end-to-end.

Companion to ``test_routes_walk_forward.py`` — the same shape of
validation applies to both /run and /walk-forward.
"""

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


def _flat_candles(n: int) -> list[dict[str, object]]:
    """``n`` flat 1h candles for a generic momentum backtest."""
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
def test_run_rejects_regime_filter_without_history(client: TestClient) -> None:
    """regime_filter requires regime_history."""
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": _flat_candles(50),
        "regime_filter": ["trending_up"],
        # NB: no regime_history
    }
    resp = client.post(
        "/api/v1/backtest/run",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "regime_filter" in resp.json()["detail"]
    assert "regime_history" in resp.json()["detail"]


@pytest.mark.unit
def test_run_rejects_regime_history_without_filter(client: TestClient) -> None:
    """The reverse pairing: history without filter must error."""
    candles = _flat_candles(50)
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": candles,
        "regime_history": ["trending_up"] * len(candles),
        # NB: no regime_filter
    }
    resp = client.post(
        "/api/v1/backtest/run",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "regime_filter" in resp.json()["detail"]
    assert "regime_history" in resp.json()["detail"]


@pytest.mark.unit
def test_run_rejects_misaligned_regime_history_length(client: TestClient) -> None:
    """A short regime_history relative to candles must yield 400."""
    candles = _flat_candles(50)
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": candles,
        "regime_history": ["trending_up"] * (len(candles) - 5),
        "regime_filter": ["trending_up"],
    }
    resp = client.post(
        "/api/v1/backtest/run",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert "regime_history" in detail
    assert "candles" in detail


@pytest.mark.unit
def test_run_accepts_well_formed_regime_args(client: TestClient) -> None:
    """End-to-end: candle-only family + valid regime args -> 200."""
    candles = _flat_candles(50)
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": candles,
        "regime_history": ["trending_up"] * len(candles),
        "regime_filter": ["trending_up"],
    }
    resp = client.post(
        "/api/v1/backtest/run",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Backwards compat: response shape is unchanged when regime args are
    # valid. We don't assert trade counts (depends on momentum heuristic
    # against flat candles) — just that the endpoint completed without
    # error.
    assert "run_id" in body
    assert "final_equity" in body


@pytest.mark.unit
def test_run_no_regime_args_unaffected(client: TestClient) -> None:
    """Backwards compat: omitting both regime fields uses the no-filter
    code path identical to pre-PR-#53 behavior."""
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": _flat_candles(50),
    }
    resp = client.post(
        "/api/v1/backtest/run",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 200, resp.text
