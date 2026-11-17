"""Runner-level tests for ``run_walk_forward``, focused on the
Tier 1 regime-filter path (PR #51).

The HTTP-level tests in ``test_routes_walk_forward.py`` cover the
schema and 400-class validation. These tests cover the runner
contract directly: per-window slicing of ``regime_history``,
travel-together validation, and the parity invariant where a
filter that admits every bar produces the same result as no
filter at all.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
    run_walk_forward,
)


def _candle(ts: str, close: float) -> Candle:
    return Candle(timestamp=ts, open=close, high=close, low=close, close=close, volume=1.0)


def _trending_candles(n: int, *, drift: float = 0.005, seed: int = 7) -> list[Candle]:
    """Trending series identical to the one used in TSMOM tests."""
    closes = [100.0 * ((1.0 + drift) ** i) * (1.0 + 0.002 * math.sin(i * 0.7 + seed)) for i in range(n)]
    return [_candle(f"2026-01-01T{i // 24:02d}:{i % 24:02d}:00+00:00", c) for i, c in enumerate(closes)]


def _tsmom_config(*, params: dict[str, Any] | None = None) -> BacktestConfig:
    return BacktestConfig(
        strategy_family="tsmom",
        strategy_params=params
        if params is not None
        else {
            "lookback_bars": 10,
            "entry_threshold": 0.0,
            "vol_lookback_bars": 5,
            "target_annual_vol": 0.15,
            "rebalance_every_bars": 5,
        },
        symbol="BTC-USDT",
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_walk_forward_rejects_partial_regime_args() -> None:
    """regime_filter and regime_history must travel together."""
    candles = _trending_candles(300)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_walk_forward(
            candles,
            _tsmom_config(),
            n_windows=3,
            regime_history=None,
            regime_filter=frozenset({"trending_up"}),
        )
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_walk_forward(
            candles,
            _tsmom_config(),
            n_windows=3,
            regime_history=["trending_up"] * len(candles),
            regime_filter=None,
        )


@pytest.mark.unit
def test_run_walk_forward_rejects_misaligned_regime_history() -> None:
    """regime_history length must match candles length."""
    candles = _trending_candles(300)
    with pytest.raises(ValueError, match="regime_history length"):
        run_walk_forward(
            candles,
            _tsmom_config(),
            n_windows=3,
            regime_history=["trending_up"] * (len(candles) - 5),
            regime_filter=frozenset({"trending_up"}),
        )


# ---------------------------------------------------------------------------
# Parity invariant
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_walk_forward_admit_all_matches_baseline() -> None:
    """Walk-forward with a regime filter that admits every bar must
    produce identical per-window train/test trade counts and final
    equities to the no-filter baseline.

    This verifies (a) the per-window slicing in run_walk_forward is
    correct, (b) the simulator's filter path is a no-op when every
    bar matches, and (c) the n_windows / train_pct math is unaffected
    by the new args.
    """
    candles = _trending_candles(300)
    regime_history = ["trending_up"] * len(candles)

    baseline = run_walk_forward(candles, _tsmom_config(), n_windows=3)
    filtered = run_walk_forward(
        candles,
        _tsmom_config(),
        n_windows=3,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(filtered.windows) == len(baseline.windows)
    assert len(filtered.windows) == 3
    for w_filtered, w_baseline in zip(filtered.windows, baseline.windows, strict=True):
        assert w_filtered.train_evaluation.total_trades == w_baseline.train_evaluation.total_trades
        assert w_filtered.test_evaluation.total_trades == w_baseline.test_evaluation.total_trades
        assert w_filtered.train_evaluation.net_pnl == pytest.approx(w_baseline.train_evaluation.net_pnl, abs=1e-6)
        assert w_filtered.test_evaluation.net_pnl == pytest.approx(w_baseline.test_evaluation.net_pnl, abs=1e-6)


# ---------------------------------------------------------------------------
# Suppression invariant
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_walk_forward_block_all_suppresses_every_window() -> None:
    """A filter set that excludes every bar should suppress trades in
    every train and test window."""
    candles = _trending_candles(300)
    regime_history = ["range_bound"] * len(candles)

    result = run_walk_forward(
        candles,
        _tsmom_config(),
        n_windows=3,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(result.windows) == 3
    for window in result.windows:
        assert window.train_evaluation.total_trades == 0
        assert window.test_evaluation.total_trades == 0
        # Zero trades -> zero pnl/fees in both halves.
        assert window.train_evaluation.net_pnl == pytest.approx(0.0, abs=1e-6)
        assert window.test_evaluation.net_pnl == pytest.approx(0.0, abs=1e-6)


# ---------------------------------------------------------------------------
# Per-window slicing correctness
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_walk_forward_per_window_slicing_uses_window_local_regime() -> None:
    """Verifies that ``regime_history`` is sliced per window, not
    applied wholesale.

    Construction: build a regime_history that is "range_bound" for the
    first half of the data and "trending_up" for the second half. With
    a single window and 50% train/test split, the train slice is the
    first half (range_bound -> all suppressed) and the test slice is
    the second half (trending_up -> not suppressed). If the runner
    failed to slice, we'd see the same trade-counts in train and test.
    """
    candles = _trending_candles(200)
    half = len(candles) // 2
    regime_history = ["range_bound"] * half + ["trending_up"] * (len(candles) - half)

    result = run_walk_forward(
        candles,
        _tsmom_config(),
        n_windows=1,
        train_pct=0.5,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(result.windows) == 1
    window = result.windows[0]
    # Train half is entirely range_bound -> suppressed -> no trades
    # (and therefore zero pnl from a zero-cost zero-trade run).
    assert window.train_evaluation.total_trades == 0
    assert window.train_evaluation.net_pnl == pytest.approx(0.0, abs=1e-6)
    # Test half is entirely trending_up -> the filter is a no-op for
    # this slice. We don't assert a positive trade count (synthetic
    # series may go flat under TSMOM rebalance cadence) but if the
    # slicing were broken — e.g. the full-series regime were used —
    # the test slice would also be suppressed and total_trades would
    # always be 0. To make the assertion robust, we compare against
    # the no-filter baseline run on the test slice alone.
    test_slice_only = run_backtest(candles[half:], _tsmom_config())
    assert window.test_evaluation.total_trades == test_slice_only.evaluation.total_trades
