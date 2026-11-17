"""Unit tests for the pairs trading algorithm.

Reference: Chan, *Algorithmic Trading*, Chapter 2 (cointegration) and
Chapter 3 (Bollinger band mean reversion).

Tests use synthetic data with known properties so we can assert exact
algebraic outcomes: a perfectly correlated pair has a known beta, a
random walk has a near-zero ADF t-stat, white noise has a strongly
negative one, and a sinusoidal spread produces both long and short
trades that wash out at exactly the strategy's mean-reversion mean.
"""

from __future__ import annotations

import math
import random

import pytest
from backtest_engine_svc.pairs_trading import (
    PairsTrade,
    PairsTradingParams,
    adf_test_statistic,
    cointegration_test,
    compute_hedge_ratio,
    simulate_pairs_trading,
)

# ---------------------------------------------------------------------------
# Hedge ratio
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_hedge_ratio_perfect_correlation() -> None:
    """y = 2*x exactly -> beta = 2.0."""
    x = [1.0, 2.0, 3.0, 4.0, 5.0]
    y = [2.0, 4.0, 6.0, 8.0, 10.0]
    assert compute_hedge_ratio(y, x) == pytest.approx(2.0, abs=1e-12)


@pytest.mark.unit
def test_hedge_ratio_synthetic_data_with_intercept() -> None:
    """y = 3 + 0.5*x has slope 0.5 (intercept absorbed)."""
    x = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]
    y = [3.0 + 0.5 * xi for xi in x]
    assert compute_hedge_ratio(y, x) == pytest.approx(0.5, abs=1e-12)


@pytest.mark.unit
def test_hedge_ratio_zero_variance_x_raises() -> None:
    """Constant x has no information for the slope."""
    x = [5.0, 5.0, 5.0, 5.0]
    y = [1.0, 2.0, 3.0, 4.0]
    with pytest.raises(ValueError, match="zero variance"):
        compute_hedge_ratio(y, x)


@pytest.mark.unit
def test_hedge_ratio_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="same length"):
        compute_hedge_ratio([1.0, 2.0], [1.0, 2.0, 3.0])


@pytest.mark.unit
def test_hedge_ratio_too_few_points_raises() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        compute_hedge_ratio([1.0], [1.0])


# ---------------------------------------------------------------------------
# ADF test
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_adf_white_noise_negative_tstat() -> None:
    """White noise around 0 strongly rejects unit root (t < -3)."""
    rng = random.Random(42)
    series = [rng.gauss(0.0, 1.0) for _ in range(200)]
    t_stat = adf_test_statistic(series)
    # Critical 99% value is -3.46; white noise should be much lower.
    assert t_stat < -3.0, f"expected t < -3 for white noise, got {t_stat}"


@pytest.mark.unit
def test_adf_random_walk_near_zero_tstat() -> None:
    """Random walk has a unit root -> t-stat cannot reject."""
    rng = random.Random(42)
    series = [0.0]
    for _ in range(199):
        series.append(series[-1] + rng.gauss(0.0, 1.0))
    t_stat = adf_test_statistic(series)
    # A random walk should NOT be far below -2.87 (95% threshold).
    assert t_stat > -2.5, f"random walk should not reject H0, got {t_stat}"


@pytest.mark.unit
def test_adf_too_short_raises() -> None:
    with pytest.raises(ValueError, match="at least 10"):
        adf_test_statistic([1.0, 2.0, 3.0])


@pytest.mark.unit
def test_adf_constant_series_returns_zero() -> None:
    """A flat line has zero residual variance — degenerate, returns 0."""
    series = [5.0] * 50
    assert adf_test_statistic(series) == 0.0


# ---------------------------------------------------------------------------
# CADF (cointegration) test
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_cointegration_detects_synthetic_pair() -> None:
    """y = 2*x + stationary_noise -> beta ~= 2 and very negative t."""
    rng = random.Random(42)
    xs: list[float] = [0.0]
    for _ in range(199):
        xs.append(xs[-1] + rng.gauss(0.0, 1.0))
    ys = [2.0 * xs[i] + rng.gauss(0.0, 0.3) for i in range(len(xs))]

    beta, t_stat = cointegration_test(ys, xs)
    assert beta == pytest.approx(2.0, abs=0.05), f"beta drifted: {beta}"
    # MacKinnon 95% critical value for two-variable cointegration is
    # roughly -3.36 at n~250. Our synthetic noise is so tight the test
    # crushes it well below that.
    assert t_stat < -3.5, f"expected strongly negative t, got {t_stat}"


@pytest.mark.unit
def test_cointegration_independent_random_walks_does_not_reject() -> None:
    """Two unrelated random walks -> t-stat near zero, no cointegration."""
    rng = random.Random(123)
    a: list[float] = [0.0]
    b: list[float] = [0.0]
    for _ in range(199):
        a.append(a[-1] + rng.gauss(0.0, 1.0))
        b.append(b[-1] + rng.gauss(0.0, 1.0))

    _beta, t_stat = cointegration_test(a, b)
    assert t_stat > -3.0, f"unrelated walks should not appear cointegrating, got {t_stat}"


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def _sine_pair(n: int, *, amplitude: float = 5.0, period: float = 0.5) -> tuple[list[float], list[float]]:
    """y = x + amplitude * sin(period * t); x has small variance.

    The hedge ratio fitted on the warm-up window is approximately 1.0
    (after the small sine on x), so the spread is dominated by the
    second sine term and oscillates around 0 with z-crossings.
    """
    x = [100.0 + math.sin(i * 0.05) * 0.5 for i in range(n)]
    y = [x[i] + amplitude * math.sin(i * period) for i in range(n)]
    return y, x


@pytest.mark.unit
def test_simulate_no_trades_when_lookback_too_small() -> None:
    """Series shorter than lookback + 2 produces no trades."""
    y = [100.0] * 5
    x = [100.0] * 5
    params = PairsTradingParams(lookback=20)
    trades, equity, curve = simulate_pairs_trading(y, x, params)
    assert trades == []
    assert equity == 100_000.0
    assert curve == [100_000.0] * 5


@pytest.mark.unit
def test_simulate_returns_trades_on_oscillating_spread() -> None:
    """Sinusoidal spread crosses Bollinger thresholds repeatedly."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    trades, _equity, curve = simulate_pairs_trading(y, x, params, slippage_bps=0, fee_rate_bps=0)
    assert len(trades) >= 10, f"expected many trades on sine spread, got {len(trades)}"
    assert len(curve) == len(y)
    # Every trade should report consistent indices.
    for t in trades:
        assert isinstance(t, PairsTrade)
        assert t.entry_idx < t.exit_idx
        assert t.side in {"long_spread", "short_spread"}


@pytest.mark.unit
def test_simulate_long_short_symmetry() -> None:
    """A symmetric oscillation generates both long and short trades."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    trades, _equity, _curve = simulate_pairs_trading(y, x, params, slippage_bps=0, fee_rate_bps=0)
    sides = [t.side for t in trades]
    assert sides.count("long_spread") >= 1, "no long-spread trades on symmetric oscillation"
    assert sides.count("short_spread") >= 1, "no short-spread trades on symmetric oscillation"


@pytest.mark.unit
def test_simulate_costs_reduce_pnl() -> None:
    """Higher fees + slippage strictly reduce final equity (same path)."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)

    _, eq_zero, _ = simulate_pairs_trading(y, x, params, slippage_bps=0.0, fee_rate_bps=0.0)
    _, eq_high, _ = simulate_pairs_trading(y, x, params, slippage_bps=50.0, fee_rate_bps=50.0)
    assert eq_high < eq_zero, f"high fees should reduce equity ({eq_high} >= {eq_zero})"


@pytest.mark.unit
def test_simulate_zero_variance_partner_handles_gracefully() -> None:
    """Constant x makes hedge-ratio fit fail -> empty trade list, no crash."""
    y = [100.0 + math.sin(i * 0.5) for i in range(100)]
    x = [50.0] * 100  # constant -> zero variance
    params = PairsTradingParams(lookback=20)
    trades, equity, curve = simulate_pairs_trading(y, x, params)
    assert trades == []
    assert equity == 100_000.0
    assert len(curve) == len(y)


@pytest.mark.unit
def test_simulate_force_closes_open_position_at_end() -> None:
    """An open position at the last bar must be closed in the trade list."""
    # Trend that crosses entry on the way up and never returns to exit.
    n = 100
    x = [100.0 + math.sin(i * 0.05) * 0.5 for i in range(n)]
    # Strong one-sided drift in y so the spread only crosses upward.
    y = [x[i] + i * 0.5 for i in range(n)]

    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    trades, _equity, curve = simulate_pairs_trading(y, x, params, slippage_bps=0, fee_rate_bps=0)
    # At least one trade should exist and its exit_idx should be the
    # final bar (the force-close path).
    assert trades, "expected at least one forced-close trade"
    assert trades[-1].exit_idx == n - 1
    # Curve length matches inputs.
    assert len(curve) == n


@pytest.mark.unit
def test_simulate_length_mismatch_raises() -> None:
    """Mismatched series lengths must raise."""
    params = PairsTradingParams(lookback=20)
    with pytest.raises(ValueError, match="same length"):
        simulate_pairs_trading([1.0, 2.0, 3.0], [1.0, 2.0], params)


@pytest.mark.unit
def test_simulate_pnl_matches_equity_change() -> None:
    """Sum of trade PnLs must equal final_equity - initial_capital."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    trades, equity, _curve = simulate_pairs_trading(y, x, params, slippage_bps=5.0, fee_rate_bps=10.0)
    pnl_sum = sum(t.pnl for t in trades)
    assert equity - 100_000.0 == pytest.approx(pnl_sum, abs=1e-6)


@pytest.mark.unit
def test_params_defaults_match_chan_bollinger_band() -> None:
    """The defaults should match Chan's standard Bollinger-band settings."""
    p = PairsTradingParams()
    assert p.lookback == 20
    assert p.entry_zscore == 1.0
    assert p.exit_zscore == 0.0


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 — PR #52)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_regime_filter_matches_baseline_when_filter_excludes_no_bars() -> None:
    """A regime filter that admits every bar must reproduce the
    no-filter baseline byte-for-byte (parity invariant)."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    regime_history = ["trending_up"] * len(y)

    baseline_trades, baseline_equity, baseline_curve = simulate_pairs_trading(
        y, x, params, slippage_bps=0.0, fee_rate_bps=0.0
    )
    filtered_trades, filtered_equity, filtered_curve = simulate_pairs_trading(
        y,
        x,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(filtered_trades) == len(baseline_trades)
    assert filtered_equity == pytest.approx(baseline_equity, abs=1e-9)
    assert len(filtered_curve) == len(baseline_curve)
    for ft, bt in zip(filtered_trades, baseline_trades, strict=True):
        assert ft.entry_idx == bt.entry_idx
        assert ft.exit_idx == bt.exit_idx
        assert ft.side == bt.side
        assert ft.pnl == pytest.approx(bt.pnl, abs=1e-9)


@pytest.mark.unit
def test_simulate_regime_filter_excludes_signal_eval_on_non_matching_bars() -> None:
    """Regime never matches -> no trades fire (other than end-of-data
    force-close, which only triggers when an entry already happened —
    so an all-suppressed run produces zero trades total)."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    regime_history = ["range_bound"] * len(y)

    trades, equity, curve = simulate_pairs_trading(
        y,
        x,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert len(curve) == len(y)
    # Curve should be flat at initial_capital because no entries fired.
    assert all(v == pytest.approx(100_000.0, abs=1e-9) for v in curve)


@pytest.mark.unit
def test_simulate_regime_filter_open_position_holds_across_non_matching_regimes() -> None:
    """A position opened under a matching regime stays open across a
    block of non-matching bars — neither an early exit on z-score nor
    a force-close on regime change should fire mid-data.

    Construction: build a series where the spread crosses entry early
    in a trending_up window, then flip the regime to range_bound for a
    middle stretch (during which the spread would normally cross exit),
    then return to trending_up at the end so the position closes
    normally (or, failing that, force-closes at the last bar)."""
    y, x = _sine_pair(n=300)
    params = PairsTradingParams(lookback=20, entry_zscore=1.0, exit_zscore=0.0)
    n = len(y)
    # First third + last third: trending_up (filter passes).
    # Middle third: range_bound (filter blocks).
    third = n // 3
    regime_history = ["trending_up"] * third + ["range_bound"] * third + ["trending_up"] * (n - 2 * third)

    trades, _equity, curve = simulate_pairs_trading(
        y,
        x,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(curve) == n
    # No trade should have its exit_idx land in the middle third
    # (range_bound bars are gated, so the simulator can't close there).
    middle_start = third
    middle_end = 2 * third
    for trade in trades:
        in_middle = middle_start <= trade.exit_idx < middle_end
        assert not in_middle, (
            f"trade exited at idx={trade.exit_idx} which lies in the "
            f"range_bound block [{middle_start}, {middle_end}) — the "
            "filter should have blocked the exit signal there"
        )


@pytest.mark.unit
def test_simulate_regime_filter_requires_both_args_or_neither() -> None:
    """Either pass both regime args or neither — half-and-half raises."""
    y, x = _sine_pair(n=100)
    params = PairsTradingParams(lookback=20)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        simulate_pairs_trading(
            y,
            x,
            params,
            regime_history=["trending_up"] * len(y),
            regime_filter=None,
        )
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        simulate_pairs_trading(
            y,
            x,
            params,
            regime_history=None,
            regime_filter=frozenset({"trending_up"}),
        )


@pytest.mark.unit
def test_simulate_regime_filter_raises_on_mismatched_history_length() -> None:
    """regime_history must be index-parallel to y / x."""
    y, x = _sine_pair(n=100)
    params = PairsTradingParams(lookback=20)
    with pytest.raises(ValueError, match="regime_history length"):
        simulate_pairs_trading(
            y,
            x,
            params,
            regime_history=["trending_up"] * (len(y) - 5),
            regime_filter=frozenset({"trending_up"}),
        )
