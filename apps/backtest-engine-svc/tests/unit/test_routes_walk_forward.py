"""Tests for the /walk-forward endpoint, focused on the funding_rates
and partner_candles pass-through added so that funding_arb and
pairs_trading families can be walk-forward-validated through the same
HTTP surface as candle-only families.

Why this exists separately from ``test_runner.py``: the runner-level
tests cover ``run_walk_forward`` directly. These tests cover the HTTP
boundary — schema acceptance, 400-class validation errors, and the
end-to-end route handler.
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


def _ramp_candles(n: int, *, start_price: float = 100.0) -> list[dict[str, object]]:
    """Generate n candles with a slight upward drift so a per-bar
    evaluator has data to react to (avoids the pathological flat-line
    case where no signals fire and the engine returns 0 trades)."""
    out: list[dict[str, object]] = []
    price = start_price
    for i in range(n):
        nxt = price * (1.0 + 0.001 * (1 if i % 7 != 0 else -1))
        out.append(
            {
                "timestamp": f"2026-01-{1 + (i // 24):02d}T{i % 24:02d}:00:00+00:00",
                "open": price,
                "high": max(price, nxt) * 1.002,
                "low": min(price, nxt) * 0.998,
                "close": nxt,
                "volume": 10.0,
            }
        )
        price = nxt
    return out


@pytest.mark.unit
def test_walk_forward_funding_arb_rejects_missing_funding_rates(client: TestClient) -> None:
    """The endpoint must surface a 400 when a funding_arb request omits
    funding_rates — symmetrical to the /run endpoint's validation."""
    payload: dict[str, object] = {
        "strategy_family": "funding_arb",
        "symbol": "BTC-USDT",
        "candles": _ramp_candles(200),
        # NB: no funding_rates
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "funding_rates" in resp.json()["detail"]


@pytest.mark.unit
def test_walk_forward_pairs_trading_rejects_missing_partner_candles(client: TestClient) -> None:
    payload: dict[str, object] = {
        "strategy_family": "pairs_trading",
        "symbol": "BTC-USDT",
        "candles": _ramp_candles(200),
        "strategy_params": {"partner_symbol": "ETH-USDT"},
        # NB: no partner_candles
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "partner_candles" in resp.json()["detail"]


@pytest.mark.unit
def test_walk_forward_pairs_trading_requires_partner_symbol_param(client: TestClient) -> None:
    payload: dict[str, object] = {
        "strategy_family": "pairs_trading",
        "symbol": "BTC-USDT",
        "candles": _ramp_candles(200),
        "partner_candles": _ramp_candles(200, start_price=200.0),
        "strategy_params": {},  # missing partner_symbol
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "partner_symbol" in resp.json()["detail"]


@pytest.mark.unit
def test_walk_forward_funding_arb_runs_with_filtered_rates(client: TestClient) -> None:
    """End-to-end: a funding_arb request with funding_rates produces a
    valid summary response. Funding events are filtered per window by
    the runner."""
    candles = _ramp_candles(300)
    funding_rates = [
        {"funding_time": candles[i]["timestamp"], "funding_rate": 0.0002 if i % 16 == 0 else -0.0002}
        for i in range(0, 300, 8)
    ]
    payload: dict[str, object] = {
        "strategy_family": "funding_arb",
        "symbol": "BTC-USDT",
        "candles": candles,
        "funding_rates": funding_rates,
        "strategy_params": {"rate_threshold_bps": 0.5, "hold_hours": 8},
        "n_windows": 3,
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["n_windows"] == 3
    assert 0.0 <= body["consistency_score"] <= 1.0


@pytest.mark.unit
def test_walk_forward_candle_only_family_unaffected(client: TestClient) -> None:
    """Backwards compat: the new optional fields don't change behavior
    for non-pairs/non-funding families."""
    payload: dict[str, object] = {
        "strategy_family": "momentum",
        "symbol": "BTC-USDT",
        "candles": _ramp_candles(300),
        "n_windows": 3,
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["n_windows"] == 3


# ---------------------------------------------------------------------------
# Regime filter validation (Tier 1 — PR #51)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_walk_forward_rejects_regime_filter_without_history(client: TestClient) -> None:
    """regime_filter requires regime_history (and vice versa)."""
    payload: dict[str, object] = {
        "strategy_family": "tsmom",
        "symbol": "BTC-USDT",
        "candles": _ramp_candles(300),
        "n_windows": 3,
        "regime_filter": ["trending_up"],
        # NB: no regime_history
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "regime_filter" in resp.json()["detail"]
    assert "regime_history" in resp.json()["detail"]


@pytest.mark.unit
def test_walk_forward_rejects_regime_history_without_filter(client: TestClient) -> None:
    """The reverse pairing must also error: history without filter."""
    candles = _ramp_candles(300)
    payload: dict[str, object] = {
        "strategy_family": "tsmom",
        "symbol": "BTC-USDT",
        "candles": candles,
        "n_windows": 3,
        "regime_history": ["trending_up"] * len(candles),
        # NB: no regime_filter
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    assert "regime_filter" in resp.json()["detail"]
    assert "regime_history" in resp.json()["detail"]


@pytest.mark.unit
def test_walk_forward_rejects_misaligned_regime_history_length(client: TestClient) -> None:
    """A short or long regime_history relative to candles must yield 400."""
    candles = _ramp_candles(300)
    payload: dict[str, object] = {
        "strategy_family": "tsmom",
        "symbol": "BTC-USDT",
        "candles": candles,
        "n_windows": 3,
        "regime_history": ["trending_up"] * (len(candles) - 5),
        "regime_filter": ["trending_up"],
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert "regime_history" in detail
    assert "candles" in detail


@pytest.mark.unit
def test_walk_forward_accepts_well_formed_regime_args(client: TestClient) -> None:
    """End-to-end: candle-only family + valid regime args -> 200."""
    candles = _ramp_candles(300)
    payload: dict[str, object] = {
        "strategy_family": "tsmom",
        "symbol": "BTC-USDT",
        "candles": candles,
        "n_windows": 3,
        "regime_history": ["trending_up"] * len(candles),
        "regime_filter": ["trending_up"],
    }
    resp = client.post(
        "/api/v1/backtest/walk-forward",
        json=payload,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["n_windows"] == 3
