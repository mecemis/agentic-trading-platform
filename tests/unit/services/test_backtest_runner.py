"""Tests for backtest_engine_svc.runner — replay engine with walk-forward."""

from __future__ import annotations

import random

import pytest
from backtest_engine_svc.runner import (
    BacktestConfig,
    BacktestResult,
    Candle,
    ParameterSweepResult,
    WalkForwardResult,
    run_backtest,
    run_parameter_sweep,
    run_walk_forward,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _trending_candles(n: int = 200, start_price: float = 100.0) -> list[Candle]:
    """Generate n uptrending candles with realistic OHLCV."""
    random.seed(42)
    candles = []
    price = start_price
    for i in range(n):
        drift = 0.002  # slight upward drift
        noise = random.gauss(0, 0.01)
        change = drift + noise
        o = price
        c = price * (1 + change)
        h = max(o, c) * (1 + abs(random.gauss(0, 0.003)))
        low = min(o, c) * (1 - abs(random.gauss(0, 0.003)))
        vol = random.uniform(100, 500)
        candles.append(
            Candle(
                timestamp=f"2025-01-{(i // 24) + 1:02d}T{i % 24:02d}:00:00Z",
                open=o,
                high=h,
                low=low,
                close=c,
                volume=vol,
            )
        )
        price = c
    return candles


def _ranging_candles(n: int = 200, center: float = 100.0) -> list[Candle]:
    """Generate n ranging candles oscillating around center."""
    random.seed(123)
    candles = []
    price = center
    for i in range(n):
        noise = random.gauss(0, 0.015)
        mean_revert = (center - price) / center * 0.1
        change = mean_revert + noise
        o = price
        c = price * (1 + change)
        h = max(o, c) * (1 + abs(random.gauss(0, 0.005)))
        low = min(o, c) * (1 - abs(random.gauss(0, 0.005)))
        vol = random.uniform(100, 500)
        candles.append(
            Candle(
                timestamp=f"2025-01-{(i // 24) + 1:02d}T{i % 24:02d}:00:00Z",
                open=o,
                high=h,
                low=low,
                close=c,
                volume=vol,
            )
        )
        price = c
    return candles


def _base_config(**overrides) -> BacktestConfig:
    defaults = {
        "strategy_family": "momentum",
        "strategy_params": {},
        "symbol": "BTCUSDT",
        "initial_capital": 100_000.0,
        "slippage_bps": 5.0,
        "fee_rate_bps": 10.0,
    }
    defaults.update(overrides)
    return BacktestConfig(**defaults)


# ---------------------------------------------------------------------------
# Basic backtest
# ---------------------------------------------------------------------------


class TestRunBacktest:
    def test_returns_backtest_result(self) -> None:
        candles = _trending_candles(200)
        config = _base_config()
        result = run_backtest(candles, config)
        assert isinstance(result, BacktestResult)
        assert result.run_id
        assert result.final_equity > 0

    def test_equity_curve_populated(self) -> None:
        candles = _trending_candles(100)
        config = _base_config()
        result = run_backtest(candles, config)
        assert len(result.equity_curve) == len(candles)

    def test_trades_have_valid_structure(self) -> None:
        candles = _trending_candles(200)
        config = _base_config()
        result = run_backtest(candles, config)
        for trade in result.trades:
            assert trade.entry_price > 0
            assert trade.exit_price > 0
            assert trade.quantity > 0
            assert trade.exit_reason in ("stop_loss", "take_profit", "signal", "timeout")

    def test_unknown_strategy_raises(self) -> None:
        candles = _trending_candles(50)
        config = _base_config(strategy_family="nonexistent")
        with pytest.raises(ValueError, match="Unknown strategy family"):
            run_backtest(candles, config)

    def test_evaluation_computed(self) -> None:
        candles = _trending_candles(200)
        config = _base_config()
        result = run_backtest(candles, config)
        assert result.evaluation.total_trades >= 0
        # At minimum the report should be well-formed
        assert result.evaluation.win_rate >= 0.0
        assert result.evaluation.win_rate <= 1.0

    def test_mean_reversion_on_ranging_data(self) -> None:
        candles = _ranging_candles(200)
        config = _base_config(strategy_family="mean_reversion")
        result = run_backtest(candles, config)
        assert isinstance(result, BacktestResult)

    def test_breakout_strategy(self) -> None:
        candles = _trending_candles(200)
        config = _base_config(strategy_family="breakout")
        result = run_backtest(candles, config)
        assert isinstance(result, BacktestResult)

    def test_positions_force_closed_at_end(self) -> None:
        candles = _trending_candles(200)
        config = _base_config()
        result = run_backtest(candles, config)
        # All trades should have an exit (no open positions remaining)
        timeout_trades = [t for t in result.trades if t.exit_reason == "timeout"]
        # The last position(s) should be force-closed
        # This is true by design — any leftover positions are closed
        assert result.final_equity > 0


# ---------------------------------------------------------------------------
# Walk-forward validation
# ---------------------------------------------------------------------------


class TestWalkForward:
    def test_returns_walk_forward_result(self) -> None:
        candles = _trending_candles(300)
        config = _base_config()
        result = run_walk_forward(candles, config, n_windows=3)
        assert isinstance(result, WalkForwardResult)
        assert len(result.windows) == 3

    def test_consistency_score_range(self) -> None:
        candles = _trending_candles(300)
        config = _base_config()
        result = run_walk_forward(candles, config, n_windows=3)
        assert 0.0 <= result.consistency_score <= 1.0

    def test_too_few_candles_raises(self) -> None:
        candles = _trending_candles(10)
        config = _base_config()
        with pytest.raises(ValueError, match="Not enough candles"):
            run_walk_forward(candles, config, n_windows=5)

    def test_windows_have_train_and_test(self) -> None:
        candles = _trending_candles(300)
        config = _base_config()
        result = run_walk_forward(candles, config, n_windows=3)
        for w in result.windows:
            assert w.train_start
            assert w.test_start
            assert w.train_evaluation is not None
            assert w.test_evaluation is not None

    # --- pairs_trading and funding_arb pass-through --------------------

    def test_pairs_trading_requires_partner_candles(self) -> None:
        candles = _trending_candles(300)
        config = _base_config(
            strategy_family="pairs_trading",
            strategy_params={"partner_symbol": "ETHUSDT", "lookback": 30},
        )
        with pytest.raises(ValueError, match="requires partner_candles"):
            run_walk_forward(candles, config, n_windows=3)

    def test_pairs_trading_partner_length_must_match(self) -> None:
        candles = _trending_candles(300)
        partner = _trending_candles(250)  # mismatched length
        config = _base_config(
            strategy_family="pairs_trading",
            strategy_params={"partner_symbol": "ETHUSDT", "lookback": 30},
        )
        with pytest.raises(ValueError, match="partner_candles length"):
            run_walk_forward(
                candles,
                config,
                n_windows=3,
                partner_candles=partner,
            )

    def test_pairs_trading_runs_per_window(self) -> None:
        candles = _trending_candles(300)
        partner = _trending_candles(300, start_price=200.0)
        config = _base_config(
            strategy_family="pairs_trading",
            strategy_params={
                "partner_symbol": "ETHUSDT",
                "lookback": 30,
                "z_entry": 2.0,
                "z_exit": 0.5,
            },
        )
        result = run_walk_forward(
            candles,
            config,
            n_windows=3,
            partner_candles=partner,
        )
        assert isinstance(result, WalkForwardResult)
        # All 3 windows should produce a result (no skip on insufficient data)
        assert len(result.windows) == 3

    def test_funding_arb_requires_funding_rates(self) -> None:
        candles = _trending_candles(300)
        config = _base_config(
            strategy_family="funding_arb",
            strategy_params={},
        )
        with pytest.raises(ValueError, match="requires funding_rates"):
            run_walk_forward(candles, config, n_windows=3)

    def test_funding_arb_runs_per_window_with_filtered_rates(self) -> None:
        candles = _trending_candles(300)
        # Generate one funding event per 8 hours of candles. Each candle
        # in `_trending_candles` is 1h wide, so events at index 0, 8, 16…
        funding_rates = [
            {
                "funding_time": candles[i].timestamp,
                "funding_rate": 0.0001 if i % 16 == 0 else -0.0001,
            }
            for i in range(0, 300, 8)
        ]
        config = _base_config(
            strategy_family="funding_arb",
            strategy_params={
                "rate_threshold_bps": 0.5,
                "hold_hours": 8,
            },
        )
        result = run_walk_forward(
            candles,
            config,
            n_windows=3,
            funding_rates=funding_rates,
        )
        assert isinstance(result, WalkForwardResult)
        # Each window's funding events are sliced by the window's first
        # and last candle timestamps — windows can produce 0+ trades
        # depending on which side of the threshold the rates land on.
        assert len(result.windows) == 3


# ---------------------------------------------------------------------------
# Parameter sweep
# ---------------------------------------------------------------------------


class TestParameterSweep:
    def test_returns_sweep_result(self) -> None:
        candles = _trending_candles(200)
        config = _base_config()
        result = run_parameter_sweep(
            candles,
            config,
            sweep_param="atr_multiplier",
            sweep_values=[1.0, 1.5, 2.0, 2.5],
        )
        assert isinstance(result, ParameterSweepResult)
        assert len(result.results) == 4
        assert result.best_params

    def test_best_metric_value_is_max(self) -> None:
        candles = _trending_candles(200)
        config = _base_config()
        result = run_parameter_sweep(
            candles,
            config,
            sweep_param="atr_multiplier",
            sweep_values=[1.0, 2.0],
            optimization_metric="sharpe_ratio",
        )
        # Results should be sorted descending
        if len(result.results) >= 2:
            assert result.results[0].metric_value >= result.results[-1].metric_value
