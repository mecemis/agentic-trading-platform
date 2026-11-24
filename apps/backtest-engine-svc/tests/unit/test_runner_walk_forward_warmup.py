"""Look-ahead-leakage tests for ``run_walk_forward``'s warmup history.

Each test segment is extended backwards by ``warmup_bars`` so rolling
indicators are valid at the real test boundary; trades that enter inside
the warmup region are filtered out of ``test_evaluation``.

The tests use a test-only ``spike`` evaluator: it goes long on a bar whose
volume is far above its 20-bar average and closes on the next ordinary bar.
Its single indicator (``volume_ratio``) needs 20 bars of history, which makes
the warmup effect observable with small synthetic series.

They prove three things:

1. ``warmup_bars=0`` keeps the old behaviour.
2. A trade whose entry bar lies in the warmup region never counts in
   ``test_evaluation``.
3. The warmup-extended test segment matches a direct backtest over the full
   series filtered to the test region.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from backtest_engine_svc.runner import (
    PAIRS_TRADING_FAMILY,
    TSMOM_FAMILY,
    BacktestConfig,
    Candle,
    _compute_warmup_bars_for_family,
    run_backtest,
    run_walk_forward,
)
from platform_strategies.evaluators import EVALUATOR_REGISTRY, StrategySignal

pytestmark = pytest.mark.unit

_BASE_TS = datetime(2026, 1, 1, tzinfo=UTC)
_SPIKE_FAMILY = "spike_test"
_SPIKE_RATIO = 5.0


class _SpikeEvaluator:
    """Long on a volume spike, close on the next ordinary bar."""

    def evaluate(self, features: dict[str, float], strategy_params: dict[str, Any]) -> StrategySignal | None:
        ratio = features.get("volume_ratio")
        if ratio is None:
            return None
        direction = "long" if ratio >= _SPIKE_RATIO else "close_long"
        return StrategySignal(
            strategy_id=strategy_params["strategy_id"],
            strategy_version="1.0.0",
            symbol=strategy_params["symbol"],
            direction=direction,
            confidence=1.0,
            entry_price=Decimal(str(features["close"])),
            stop_loss=None,
            take_profit=None,
            rationale="volume spike" if direction == "long" else "spike over",
        )


@pytest.fixture(autouse=True)
def _register_spike_evaluator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(EVALUATOR_REGISTRY, _SPIKE_FAMILY, _SpikeEvaluator)


def _ts(i: int) -> str:
    return (_BASE_TS + timedelta(hours=i)).isoformat()


def _candle(ts: str, close: float, volume: float = 100.0) -> Candle:
    return Candle(timestamp=ts, open=close, high=close * 1.001, low=close * 0.999, close=close, volume=volume)


def _spike_config() -> BacktestConfig:
    return BacktestConfig(
        strategy_family=_SPIKE_FAMILY,
        strategy_params={},
        symbol="ETH-USDT",
        initial_capital=100_000.0,
        # Zero slippage: the fill simulator draws it at random, which would
        # make the PnL comparisons below nondeterministic.
        slippage_bps=0.0,
        fee_rate_bps=10.0,
        fill_probability=1.0,
    )


def _series_with_spikes_at(n: int, spike_indices: list[int], *, drift: float = 0.001) -> list[Candle]:
    """n hourly candles with a gentle drift and volume spikes at the given indices."""
    closes = [100.0]
    for i in range(1, n):
        rate = 0.01 if i in spike_indices else drift
        closes.append(closes[-1] * (1.0 + rate))
    volumes = [1_000_000.0 if i in spike_indices else 100.0 + i for i in range(n)]
    return [_candle(_ts(i), closes[i], volumes[i]) for i in range(n)]


# ---------------------------------------------------------------------------
# Auto-derived warmup
# ---------------------------------------------------------------------------


def test_warmup_for_tsmom_is_its_lookback() -> None:
    cfg = BacktestConfig(strategy_family=TSMOM_FAMILY, strategy_params={"lookback_bars": 168}, symbol="BTC-USDT")
    assert _compute_warmup_bars_for_family(cfg) == 168


def test_warmup_for_pairs_is_twice_the_lookback() -> None:
    cfg = BacktestConfig(strategy_family=PAIRS_TRADING_FAMILY, strategy_params={"lookback_bars": 60}, symbol="X")
    assert _compute_warmup_bars_for_family(cfg) == 120


def test_warmup_for_generic_families_is_conservative() -> None:
    for family in ("momentum", "mean_reversion", "breakout", "trend_following"):
        cfg = BacktestConfig(strategy_family=family, strategy_params={}, symbol="BTC-USDT")
        assert _compute_warmup_bars_for_family(cfg) == 200


# ---------------------------------------------------------------------------
# Backward compatibility
# ---------------------------------------------------------------------------


def test_walk_forward_warmup_zero_runs_every_window() -> None:
    candles = _series_with_spikes_at(200, [40, 90, 140, 190])
    result = run_walk_forward(candles, _spike_config(), n_windows=4, train_pct=0.70, warmup_bars=0)
    assert len(result.windows) == 4


def test_without_warmup_a_test_segment_misses_its_signal() -> None:
    """The bug the warmup fixes: a 15-bar test segment never sees a valid indicator."""
    candles = _series_with_spikes_at(200, [40])
    # window 0: train [0:35], test [35:50]; the spike at 40 has only 5 bars of test history.
    result = run_walk_forward(candles, _spike_config(), n_windows=4, train_pct=0.70, warmup_bars=0)
    assert result.windows[0].test_evaluation.total_trades == 0


def test_walk_forward_default_warmup_is_auto_derived() -> None:
    """Omitting ``warmup_bars`` derives it; the boundary bar itself counts as test."""
    candles = _series_with_spikes_at(200, [35])
    # window 0: train [0:35], test [35:50]; the spike sits exactly on the boundary.
    result = run_walk_forward(candles, _spike_config(), n_windows=4, train_pct=0.70)
    assert result.windows[0].test_evaluation.total_trades == 1
    for w in result.windows[1:]:
        assert w.test_evaluation.total_trades == 0


# ---------------------------------------------------------------------------
# Look-ahead leakage (core invariant)
# ---------------------------------------------------------------------------


def test_warmup_region_trades_are_not_counted_in_test_evaluation() -> None:
    candles = _series_with_spikes_at(200, [45, 80])
    # window 0: train [0:70], test [70:100]; warmup 50 -> extended test [20:100].
    # Spike 45 fires inside the warmup region; spike 80 inside the real test region.
    result = run_walk_forward(candles, _spike_config(), n_windows=2, train_pct=0.70, warmup_bars=50)
    w0 = result.windows[0]
    assert w0.train_evaluation.total_trades == 1
    assert w0.test_evaluation.total_trades == 1


def test_spike_in_warmup_region_only_does_not_count() -> None:
    candles = _series_with_spikes_at(100, [25])
    # window 0: train [0:35], test [35:50]; warmup 35 -> extended test [0:50].
    result = run_walk_forward(candles, _spike_config(), n_windows=2, train_pct=0.70, warmup_bars=35)
    w0 = result.windows[0]
    assert w0.train_evaluation.total_trades == 1
    assert w0.test_evaluation.total_trades == 0


def test_signal_just_after_the_boundary_counts() -> None:
    candles = _series_with_spikes_at(100, [38])
    # window 0: test [35:50]; warmup 30 gives the indicator enough history.
    result = run_walk_forward(candles, _spike_config(), n_windows=2, train_pct=0.70, warmup_bars=30)
    assert result.windows[0].test_evaluation.total_trades == 1


def test_walk_forward_warmup_does_not_leak_future_data_into_indicators() -> None:
    with_spike = _series_with_spikes_at(100, [90])
    without_spike = _series_with_spikes_at(100, [])
    cfg = _spike_config()
    # window 1: train [50:85], test [85:100].
    result_a = run_walk_forward(with_spike, cfg, n_windows=2, train_pct=0.70, warmup_bars=30)
    result_b = run_walk_forward(without_spike, cfg, n_windows=2, train_pct=0.70, warmup_bars=30)
    assert result_a.windows[1].train_evaluation.total_trades == 0
    assert result_b.windows[1].train_evaluation.total_trades == 0
    assert result_a.windows[1].test_evaluation.total_trades == 1
    assert result_b.windows[1].test_evaluation.total_trades == 0


def test_warmup_extended_test_matches_direct_bt_subset_in_actual_test_region() -> None:
    """Ground truth: a direct backtest over the whole series, filtered to the test region."""
    candles = _series_with_spikes_at(150, [40, 80, 130])
    cfg = _spike_config()
    full = run_backtest(candles, cfg)
    assert full.evaluation.total_trades == 3

    wf = run_walk_forward(candles, cfg, n_windows=2, train_pct=0.70, warmup_bars=30)
    # window 1: test starts at global index 127.
    boundary_ts = candles[127].timestamp
    expected = [t for t in full.trades if t.entry_at >= boundary_ts]
    assert wf.windows[1].test_evaluation.total_trades == len(expected) == 1
    # Sizing uses current equity, which drifted in the full run; allow 1%.
    expected_pnl = sum(t.pnl - t.fee for t in expected)
    assert wf.windows[1].test_evaluation.net_pnl == pytest.approx(expected_pnl, rel=0.01)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_warmup_bars_negative_rejected() -> None:
    candles = _series_with_spikes_at(100, [50])
    with pytest.raises(ValueError, match="warmup_bars must be >= 0"):
        run_walk_forward(candles, _spike_config(), n_windows=2, train_pct=0.70, warmup_bars=-1)


def test_warmup_bars_larger_than_split_clamps_to_zero() -> None:
    candles = _series_with_spikes_at(50, [25])
    result = run_walk_forward(candles, _spike_config(), n_windows=2, train_pct=0.70, warmup_bars=1000)
    assert len(result.windows) == 2


def test_auto_warmup_never_loses_test_trades_for_tsmom() -> None:
    n = 300
    closes = [100.0 * ((1.0 + 0.005) ** i) * (1.0 + 0.002 * math.sin(i * 0.7)) for i in range(n)]
    candles = [_candle(_ts(i), c) for i, c in enumerate(closes)]
    cfg = BacktestConfig(
        strategy_family=TSMOM_FAMILY,
        strategy_params={
            "lookback_bars": 10,
            "entry_threshold": 0.0,
            "vol_lookback_bars": 5,
            "target_annual_vol": 0.15,
            "rebalance_every_bars": 5,
        },
        symbol="BTC-USDT",
    )
    r_zero = run_walk_forward(candles, cfg, n_windows=3, train_pct=0.70, warmup_bars=0)
    r_auto = run_walk_forward(candles, cfg, n_windows=3, train_pct=0.70)
    auto_total = sum(w.test_evaluation.total_trades for w in r_auto.windows)
    zero_total = sum(w.test_evaluation.total_trades for w in r_zero.windows)
    assert auto_total >= zero_total
