"""Runner-level integration tests for the tsmom dispatch path.

These tests exercise ``run_backtest`` end-to-end on the single-symbol
TSMOM code path: candles flow through ``_run_tsmom_backtest`` and we
expect a populated :class:`BacktestResult` with non-zero trades when
the synthetic series trends.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
)


def _candle(ts: str, close: float) -> Candle:
    """Helper: a candle with low/high/open all set to ``close``."""
    return Candle(timestamp=ts, open=close, high=close, low=close, close=close, volume=1.0)


def _trending_candles(n: int, *, drift: float, seed: int = 7) -> list[Candle]:
    """Generate ``n`` candles with compounding drift + small sine noise.

    The sine perturbation keeps realised vol > 0 so the simulator's
    vol-scaling rule will actually size positions. Without it, a pure
    geometric series has zero sample variance and TSMOM stays flat.
    """
    closes = [100.0 * ((1.0 + drift) ** i) * (1.0 + 0.002 * math.sin(i * 0.7 + seed)) for i in range(n)]
    return [_candle(f"2026-01-01T{i // 24:02d}:{i % 24:02d}:00+00:00", c) for i, c in enumerate(closes)]


def _config(*, params: dict[str, Any] | None = None) -> BacktestConfig:
    """Build a tsmom BacktestConfig with sensible test defaults.

    Defaults use a short lookback / vol_lookback so a 100-bar
    synthetic series is enough to trigger trades.
    """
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
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_tsmom_with_uptrending_synthetic() -> None:
    """End-to-end: trending series -> non-zero trades + sane metrics."""
    candles = _trending_candles(n=100, drift=0.005)
    result = run_backtest(candles, _config())

    assert result.evaluation.total_trades > 0
    assert 0.0 <= result.evaluation.win_rate <= 1.0
    assert len(result.equity_curve) == len(candles)
    # Final equity matches the curve's last value (force-close keeps
    # them in sync).
    last_equity = result.equity_curve[-1][1]
    assert result.final_equity == pytest.approx(last_equity, abs=1e-6)
    # Every trade record carries the symbol and a sensible direction.
    for trade in result.trades:
        assert trade.symbol == "BTC-USDT"
        assert trade.direction in {"long", "short"}
        # Timestamps came from the candle list, not synthesised.
        assert trade.entry_at.startswith("2026-01-01")
        assert trade.exit_at.startswith("2026-01-01")


# ---------------------------------------------------------------------------
# Insufficient candles
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_tsmom_skips_when_too_few_candles() -> None:
    """Series shorter than min_required -> no trades, equity unchanged."""
    candles = _trending_candles(n=15, drift=0.005)
    # Default lookback_bars=168 in the strategy params is much larger
    # than 15, so the simulator must short-circuit cleanly.
    result = run_backtest(candles, _config(params={}))

    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)
    assert len(result.equity_curve) == len(candles)


# ---------------------------------------------------------------------------
# Default vs custom params
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_tsmom_default_params_in_strategy_params() -> None:
    """Empty strategy_params -> Moskowitz/Pedersen defaults are applied.

    Defaults: lookback_bars=168, vol_lookback_bars=24,
    rebalance_every_bars=24. With only 200 candles we only get a few
    rebalance points but the runner must not crash.
    """
    candles = _trending_candles(n=200, drift=0.002)
    result = run_backtest(candles, _config(params={}))

    # Either zero or a small number of trades is fine — we just want
    # to confirm the defaults path doesn't error.
    assert result.evaluation.total_trades >= 0
    assert len(result.equity_curve) == len(candles)
    assert result.final_equity > 0.0


@pytest.mark.unit
def test_run_backtest_tsmom_custom_params_in_strategy_params() -> None:
    """Custom params propagate: tightening lookback yields more trades."""
    candles = _trending_candles(n=120, drift=0.005)

    tight = _config(
        params={
            "lookback_bars": 10,
            "vol_lookback_bars": 5,
            "rebalance_every_bars": 5,
        }
    )
    loose = _config(
        params={
            "lookback_bars": 60,
            "vol_lookback_bars": 30,
            "rebalance_every_bars": 30,
        }
    )

    tight_result = run_backtest(candles, tight)
    loose_result = run_backtest(candles, loose)

    # Tighter rebalance / shorter lookback -> at least as many
    # trade decisions as the looser config. We can't insist on a
    # strict inequality (synthetic data may go flat both ways) but
    # the tight setting should never produce fewer.
    assert tight_result.evaluation.total_trades >= loose_result.evaluation.total_trades


# ---------------------------------------------------------------------------
# Cost reduction
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_tsmom_higher_costs_reduce_final_equity() -> None:
    """Higher slippage + fees strictly reduce final equity (same path)."""
    candles = _trending_candles(n=100, drift=0.005)

    cheap = BacktestConfig(
        strategy_family="tsmom",
        strategy_params={
            "lookback_bars": 10,
            "vol_lookback_bars": 5,
            "rebalance_every_bars": 5,
        },
        symbol="BTC-USDT",
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive = BacktestConfig(
        strategy_family="tsmom",
        strategy_params={
            "lookback_bars": 10,
            "vol_lookback_bars": 5,
            "rebalance_every_bars": 5,
        },
        symbol="BTC-USDT",
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )

    cheap_result = run_backtest(candles, cheap)
    expensive_result = run_backtest(candles, expensive)

    # Only assert when there are trades to charge fees on; otherwise
    # both paths converge to ``initial_capital``.
    if cheap_result.evaluation.total_trades > 0:
        assert expensive_result.final_equity < cheap_result.final_equity


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 — PR #51)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_tsmom_regime_filter_blocks_all_rebalances() -> None:
    """When regime_history excludes every bar from the filter, the
    simulator should suppress every rebalance and produce zero trades.

    With a trending series the no-filter baseline normally fires, so
    proving suppression is meaningful (not a flat-line tautology).
    """
    candles = _trending_candles(n=100, drift=0.005)
    regime_history = ["range_bound"] * len(candles)
    result = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_tsmom_regime_filter_admits_all_bars_matches_baseline() -> None:
    """Filter that admits every bar must produce the same result as
    no filter (parity invariant)."""
    candles = _trending_candles(n=100, drift=0.005)
    regime_history = ["trending_up"] * len(candles)

    baseline = run_backtest(candles, _config())
    filtered = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_tsmom_rejects_partial_regime_args() -> None:
    """Either both regime args are present, or neither is."""
    candles = _trending_candles(n=100, drift=0.005)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            candles,
            _config(),
            regime_history=None,
            regime_filter=frozenset({"trending_up"}),
        )


@pytest.mark.unit
def test_run_backtest_tsmom_rejects_misaligned_regime_history() -> None:
    """regime_history length must match candles length."""
    candles = _trending_candles(n=100, drift=0.005)
    with pytest.raises(ValueError, match="regime_history length"):
        run_backtest(
            candles,
            _config(),
            regime_history=["trending_up"] * (len(candles) - 3),
            regime_filter=frozenset({"trending_up"}),
        )
