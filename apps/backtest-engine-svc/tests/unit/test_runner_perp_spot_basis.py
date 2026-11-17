"""Runner-level integration tests for the perp_spot_basis dispatch path.

Exercises ``run_backtest`` end-to-end on the perp-vs-spot basis path:
perp candles + spot partner candles flow through
``_run_perp_spot_basis_backtest`` and we expect a populated
:class:`BacktestResult` with at least one trade when the synthetic
series contains a clear basis spike + revert pattern.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
)

# ---------------------------------------------------------------------------
# Synthetic data helpers
# ---------------------------------------------------------------------------


def _candle_iso(start: datetime, i: int) -> str:
    """ISO 8601 timestamp for the i-th 1h bar starting at ``start``."""
    return (start + timedelta(hours=i)).isoformat()


def _candle(ts: str, close: float) -> Candle:
    return Candle(
        timestamp=ts,
        open=close,
        high=close,
        low=close,
        close=close,
        volume=1.0,
    )


def _basis_spike_series(
    *,
    n: int = 60,
    spike_idx: int = 25,
    spike_pct: float = 0.01,
    revert_bars: int = 10,
    start: datetime | None = None,
) -> tuple[list[Candle], list[Candle]]:
    """Build aligned perp + spot 1h candle series with a basis spike.

    - Bars [0, spike_idx): quiet ±0.01% basis noise.
    - spike_idx: perp jumps +``spike_pct`` while spot stays flat.
    - Bars (spike_idx, n): basis linearly reverts to 0 over ``revert_bars``.
    """
    start = start or datetime(2026, 1, 1, tzinfo=UTC)
    spot_price = 100.0
    perp_closes: list[float] = []
    spot_closes: list[float] = []
    for i in range(spike_idx):
        sign = 1.0 if i % 2 == 0 else -1.0
        perp_closes.append(spot_price * (1.0 + 0.0001 * sign))
        spot_closes.append(spot_price)
    # Spike bar.
    perp_closes.append(spot_price * (1.0 + spike_pct))
    spot_closes.append(spot_price)
    # Revert tail.
    for j in range(1, n - spike_idx):
        frac = max(0.0, 1.0 - j / max(1, revert_bars))
        perp_closes.append(spot_price * (1.0 + spike_pct * frac))
        spot_closes.append(spot_price)

    perp_candles = [_candle(_candle_iso(start, i), perp_closes[i]) for i in range(n)]
    spot_candles = [_candle(_candle_iso(start, i), spot_closes[i]) for i in range(n)]
    return perp_candles, spot_candles


def _config(*, params: dict[str, Any] | None = None) -> BacktestConfig:
    """Build a perp_spot_basis BacktestConfig with smaller defaults for tests."""
    return BacktestConfig(
        strategy_family="perp_spot_basis",
        strategy_params=params
        if params is not None
        else {
            "rolling_window_bars": 20,
            "entry_z": 2.0,
            "exit_z": 0.5,
            "time_stop_bars": 50,
            "per_leg_stop_pct": 0.03,
            "position_pct": 0.05,
            "cooldown_bars": 5,
        },
        symbol="BTC-USDT",
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_end_to_end() -> None:
    """Basis spike + revert → at least one long_spot_short_perp trade."""
    perp, spot = _basis_spike_series(n=60, spike_idx=25, spike_pct=0.01)
    result = run_backtest(perp, _config(), partner_candles=spot)

    assert result.evaluation.total_trades >= 1
    # V1 records direction = "long" on the TradeRecord (long-spot leg).
    assert result.trades[0].direction == "long"
    assert len(result.equity_curve) == len(perp)
    last_eq = result.equity_curve[-1][1]
    assert result.final_equity == pytest.approx(last_eq, rel=1e-6, abs=1e-3)
    for trade in result.trades:
        assert trade.symbol == "BTC-USDT"
        assert trade.exit_reason in (
            "mean_reversion",
            "time_stop",
            "per_leg_stop",
            "end_of_series",
        )


# ---------------------------------------------------------------------------
# Required-input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_missing_partner_raises() -> None:
    """Calling run_backtest with perp_spot_basis but no partner_candles raises."""
    perp, _ = _basis_spike_series(n=30)
    with pytest.raises(ValueError, match="partner_candles"):
        run_backtest(perp, _config())


# ---------------------------------------------------------------------------
# Default params (production v1 lock: 168-bar window)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_default_params_no_trades_on_short_series() -> None:
    """Empty strategy_params -> defaults (rolling_window_bars=168). On
    only 30 bars the warmup never completes, so no trade fires.
    """
    perp, spot = _basis_spike_series(n=30, spike_idx=25)
    result = run_backtest(perp, _config(params={}), partner_candles=spot)
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)
    assert len(result.equity_curve) == len(perp)


# ---------------------------------------------------------------------------
# Cost / accounting invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_costs_reduce_pnl() -> None:
    """Higher slippage + fees strictly reduce final equity."""
    perp, spot = _basis_spike_series(
        n=80,
        spike_idx=25,
        spike_pct=0.01,
        revert_bars=8,
    )
    cheap_cfg = BacktestConfig(
        strategy_family="perp_spot_basis",
        strategy_params=_config().strategy_params,
        symbol="BTC-USDT",
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive_cfg = BacktestConfig(
        strategy_family="perp_spot_basis",
        strategy_params=_config().strategy_params,
        symbol="BTC-USDT",
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    cheap = run_backtest(perp, cheap_cfg, partner_candles=spot)
    expensive = run_backtest(perp, expensive_cfg, partner_candles=spot)
    assert cheap.evaluation.total_trades == expensive.evaluation.total_trades
    if cheap.evaluation.total_trades > 0:
        assert expensive.final_equity < cheap.final_equity


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 contract)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_regime_filter_blocks() -> None:
    """When the regime filter excludes every bar, no trades fire."""
    perp, spot = _basis_spike_series(n=60, spike_idx=25, spike_pct=0.01)
    regime_history = ["ranging"] * len(perp)
    result = run_backtest(
        perp,
        _config(),
        partner_candles=spot,
        regime_history=regime_history,
        regime_filter=frozenset({"breakout"}),
    )
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_regime_filter_admits() -> None:
    """When the regime filter matches every bar, equals the no-filter baseline."""
    perp, spot = _basis_spike_series(n=60, spike_idx=25, spike_pct=0.01)
    regime_history = ["breakout"] * len(perp)
    baseline = run_backtest(perp, _config(), partner_candles=spot)
    filtered = run_backtest(
        perp,
        _config(),
        partner_candles=spot,
        regime_history=regime_history,
        regime_filter=frozenset({"breakout"}),
    )
    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_rejects_partial_regime_args() -> None:
    """regime_filter + regime_history must travel together."""
    perp, spot = _basis_spike_series(n=60, spike_idx=25)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            perp,
            _config(),
            partner_candles=spot,
            regime_history=["breakout"] * len(perp),
            regime_filter=None,
        )


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_rejects_misaligned_regime_history() -> None:
    """regime_history length must match perp_candles length."""
    perp, spot = _basis_spike_series(n=60, spike_idx=25)
    with pytest.raises(ValueError, match="regime_history"):
        run_backtest(
            perp,
            _config(),
            partner_candles=spot,
            regime_history=["breakout"] * (len(perp) - 5),
            regime_filter=frozenset({"breakout"}),
        )


# ---------------------------------------------------------------------------
# Timestamp alignment (perp + spot intersect)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_timestamp_intersection() -> None:
    """Misaligned timestamp arrays should still produce a result via inner-join.

    Build a perp series shifted by 1h from the spot series. The simulator
    runs only on the overlap.
    """
    perp, spot = _basis_spike_series(n=80, spike_idx=30, spike_pct=0.01)
    # Drop first 2 perp candles → 78 perp vs 80 spot.
    perp = perp[2:]
    result = run_backtest(perp, _config(), partner_candles=spot)
    # Equity curve length = inner-join length = 78 (perp length).
    assert len(result.equity_curve) == 78


# ---------------------------------------------------------------------------
# TradeRecord wiring (gross-of-fee identity)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_perp_spot_basis_trade_records_consistent() -> None:
    """TradeRecord fields populated correctly for the dual-leg path."""
    perp, spot = _basis_spike_series(
        n=80,
        spike_idx=25,
        spike_pct=0.01,
        revert_bars=8,
    )
    result = run_backtest(perp, _config(), partner_candles=spot)
    if result.evaluation.total_trades == 0:
        pytest.skip("synthetic data did not produce a trade")
    for tr in result.trades:
        assert tr.symbol == "BTC-USDT"
        assert tr.direction == "long"
        assert tr.entry_price > 0.0
        assert tr.exit_price > 0.0
        assert tr.quantity > 0.0
        assert tr.fee >= 0.0
        assert tr.exit_reason in (
            "mean_reversion",
            "time_stop",
            "per_leg_stop",
            "end_of_series",
        )
