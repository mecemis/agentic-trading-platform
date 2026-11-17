"""Unit tests for the time-series momentum (TSMOM) algorithm.

Reference: Moskowitz, Ooi, Pedersen, "Time series momentum",
JFE 104 (2012); Chan, *Algorithmic Trading* (2013), Chapter 6.

Tests use synthetic data with known properties so we can assert
exact algebraic outcomes: a constant series has zero realised vol,
a monotonic uptrend yields a long signal that holds until the end,
a price reversal flips a long into a short, and accounting
identities (sum of trade PnLs == final_equity - initial_capital)
hold for every cost regime.
"""

from __future__ import annotations

import math

import pytest
from backtest_engine_svc.tsmom import (
    TsmomParams,
    TsmomTrade,
    compute_lookback_return,
    compute_realized_vol_annual,
    simulate_tsmom,
)

# ---------------------------------------------------------------------------
# compute_lookback_return
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_compute_lookback_return_basic() -> None:
    """closes=[100, 110], lookback=1, idx=1 -> 0.1 exactly."""
    closes = [100.0, 110.0]
    assert compute_lookback_return(closes, 1, 1) == pytest.approx(0.1, abs=1e-12)


@pytest.mark.unit
def test_compute_lookback_return_returns_none_when_insufficient() -> None:
    """idx < lookback or idx >= len(closes) -> None (no window)."""
    closes = [100.0, 110.0, 120.0]
    assert compute_lookback_return(closes, 0, 1) is None  # idx < lookback
    assert compute_lookback_return(closes, 1, 5) is None  # window walks off start
    assert compute_lookback_return(closes, 3, 1) is None  # idx >= len


@pytest.mark.unit
def test_compute_lookback_return_handles_zero_past_price() -> None:
    """Non-positive past price yields None (defensive)."""
    closes = [0.0, 100.0]
    assert compute_lookback_return(closes, 1, 1) is None
    closes_neg = [-50.0, 100.0]
    assert compute_lookback_return(closes_neg, 1, 1) is None


@pytest.mark.unit
def test_compute_lookback_return_negative_return() -> None:
    """A drop of 20% must surface as -0.2."""
    closes = [100.0, 80.0]
    assert compute_lookback_return(closes, 1, 1) == pytest.approx(-0.2, abs=1e-12)


# ---------------------------------------------------------------------------
# compute_realized_vol_annual
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_compute_realized_vol_annual_constant_returns_zero() -> None:
    """A flat price series has zero realised vol."""
    closes = [100.0] * 50
    vol = compute_realized_vol_annual(closes, 49, 24, bars_per_year=24 * 365)
    assert vol == pytest.approx(0.0, abs=1e-12)


@pytest.mark.unit
def test_compute_realized_vol_annual_synthetic() -> None:
    """A series of alternating +1% / -1% returns has a known stdev.

    Two-point alternating returns of +/-r have sample stdev ``r``
    (Bessel-corrected for n=2). Annualised by sqrt(8760) for 1h.
    """
    closes = [100.0, 101.0, 99.99]  # +1.0%, -1.0099% (close enough for assertion)
    # Use bars_per_year=1 so annualisation is the identity.
    vol = compute_realized_vol_annual(closes, 2, 2, bars_per_year=1)
    assert vol is not None
    # Sample stdev of ~[0.01, -0.0100099] is ~0.01415.
    assert vol == pytest.approx(0.01415, rel=0.01)


@pytest.mark.unit
def test_compute_realized_vol_annual_returns_none_when_insufficient() -> None:
    """Not enough history for at least two returns -> None."""
    closes = [100.0]
    assert compute_realized_vol_annual(closes, 0, 5, bars_per_year=24 * 365) is None


@pytest.mark.unit
def test_compute_realized_vol_annual_annualisation_scaling() -> None:
    """Doubling bars_per_year multiplies vol by sqrt(2)."""
    closes = [100.0 + i * 0.5 for i in range(50)]  # gentle drift
    vol_low = compute_realized_vol_annual(closes, 49, 24, bars_per_year=100)
    vol_high = compute_realized_vol_annual(closes, 49, 24, bars_per_year=200)
    assert vol_low is not None and vol_high is not None
    assert vol_high == pytest.approx(vol_low * math.sqrt(2.0), rel=1e-9)


# ---------------------------------------------------------------------------
# simulate_tsmom — short-circuit / degenerate paths
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_no_trades_when_history_too_short() -> None:
    """Series shorter than lookback + vol_lookback + 2 -> no trades."""
    closes = [100.0] * 10
    timestamps = [f"t{i}" for i in range(10)]
    params = TsmomParams(
        lookback_bars=168,
        vol_lookback_bars=24,
        rebalance_every_bars=24,
    )
    trades, equity, curve = simulate_tsmom(closes, timestamps, params)
    assert trades == []
    assert equity == 100_000.0
    assert curve == [100_000.0] * 10


@pytest.mark.unit
def test_simulate_length_mismatch_raises() -> None:
    """Mismatched closes / timestamps must raise."""
    params = TsmomParams()
    with pytest.raises(ValueError, match="same length"):
        simulate_tsmom([1.0, 2.0, 3.0], ["t0", "t1"], params)


# ---------------------------------------------------------------------------
# simulate_tsmom — directional behaviour
# ---------------------------------------------------------------------------


def _params_short_lookback() -> TsmomParams:
    """Tight params so short synthetic series can trigger trades."""
    return TsmomParams(
        lookback_bars=10,
        entry_threshold=0.0,
        vol_lookback_bars=5,
        target_annual_vol=0.15,
        bars_per_year=24 * 365,
        rebalance_every_bars=5,
    )


def _trend_with_noise(base: float, drift: float, n: int, *, seed: int = 7) -> list[float]:
    """Compounding drift plus a small deterministic oscillation.

    A pure ``base * (1+drift)**i`` series has zero sample variance so
    the vol-scaling rule refuses to size — the simulator stays flat.
    Adding a small bounded sine perturbation keeps the trend monotonic
    in expectation while ensuring realised vol > 0.
    """
    return [base * ((1.0 + drift) ** i) * (1.0 + 0.002 * math.sin(i * 0.7 + seed)) for i in range(n)]


@pytest.mark.unit
def test_simulate_long_signal_uptrend() -> None:
    """Monotonically rising prices -> long signal triggers."""
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    trades, _equity, _curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    assert trades, "expected at least one trade on monotonic uptrend"
    assert trades[0].side == "long"


@pytest.mark.unit
def test_simulate_short_signal_downtrend() -> None:
    """Monotonically falling prices -> short signal triggers."""
    n = 60
    closes = _trend_with_noise(100.0, -0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    trades, _equity, _curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    assert trades, "expected at least one trade on monotonic downtrend"
    assert trades[0].side == "short"


@pytest.mark.unit
def test_simulate_signal_flip_closes_existing() -> None:
    """Up-then-down prices flip a long into a short -> two trades."""
    n = 80
    half = n // 2
    up = _trend_with_noise(100.0, 0.01, half, seed=3)
    last_up = up[-1]
    down = _trend_with_noise(last_up, -0.02, n - half, seed=11)
    closes = up + down
    timestamps = [f"t{i}" for i in range(len(closes))]
    params = _params_short_lookback()

    trades, _equity, _curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    sides = [t.side for t in trades]
    assert "long" in sides, f"expected a long trade in {sides}"
    assert "short" in sides, f"expected a short trade in {sides}"
    # The first trade closes via signal_flip when the second opens.
    flip_trades = [t for t in trades if t.exit_reason == "signal_flip"]
    assert flip_trades, "expected at least one signal_flip exit"


# ---------------------------------------------------------------------------
# simulate_tsmom — costs and consistency
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_costs_reduce_pnl() -> None:
    """Higher fees + slippage strictly reduce final equity (same path)."""
    n = 80
    half = n // 2
    up = _trend_with_noise(100.0, 0.01, half, seed=3)
    last_up = up[-1]
    down = _trend_with_noise(last_up, -0.02, n - half, seed=11)
    closes = up + down
    timestamps = [f"t{i}" for i in range(len(closes))]
    params = _params_short_lookback()

    _, eq_zero, _ = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    _, eq_high, _ = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    assert eq_high < eq_zero, f"high fees should reduce equity ({eq_high} >= {eq_zero})"


@pytest.mark.unit
def test_simulate_force_closes_at_end_of_data() -> None:
    """Position open at last bar -> trade emitted with exit_reason='end_of_data'."""
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    trades, _equity, _curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    assert trades, "expected at least one trade"
    assert trades[-1].exit_reason == "end_of_data", (
        f"expected last trade to be end_of_data, got {trades[-1].exit_reason}"
    )
    assert trades[-1].exit_idx == n - 1


@pytest.mark.unit
def test_simulate_pnl_matches_equity_change() -> None:
    """Sum of trade PnLs == final_equity - initial_capital."""
    n = 80
    half = n // 2
    up = _trend_with_noise(100.0, 0.01, half, seed=3)
    last_up = up[-1]
    down = _trend_with_noise(last_up, -0.02, n - half, seed=11)
    closes = up + down
    timestamps = [f"t{i}" for i in range(len(closes))]
    params = _params_short_lookback()

    trades, equity, _curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=5.0,
        fee_rate_bps=10.0,
    )
    pnl_sum = sum(t.pnl for t in trades)
    assert equity - 100_000.0 == pytest.approx(pnl_sum, abs=1e-6)


@pytest.mark.unit
def test_simulate_equity_curve_length_matches_input() -> None:
    """Equity curve has exactly len(closes) points, regardless of trades."""
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    _trades, _equity, curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    assert len(curve) == n


@pytest.mark.unit
def test_simulate_trade_records_carry_quantity_and_indices() -> None:
    """Every emitted trade is a TsmomTrade with sensible fields."""
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    trades, _equity, _curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    for t in trades:
        assert isinstance(t, TsmomTrade)
        assert t.entry_idx < t.exit_idx
        assert t.side in {"long", "short"}
        assert t.quantity >= 0.0
        assert t.exit_reason in {"signal_flip", "end_of_data"}


@pytest.mark.unit
def test_params_defaults_match_moskowitz_pedersen() -> None:
    """Defaults should match the canonical institutional setting."""
    p = TsmomParams()
    assert p.lookback_bars == 168  # 1 week of 1h bars
    assert p.entry_threshold == 0.0
    assert p.vol_lookback_bars == 24
    assert p.target_annual_vol == 0.15
    assert p.bars_per_year == 24 * 365
    assert p.rebalance_every_bars == 24


# ---------------------------------------------------------------------------
# regime_filter (Tier 1 chunk 2, PR #50) — same shape as PR #49 for funding_arb
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_regime_filter_matches_baseline_when_filter_excludes_no_bars() -> None:
    """A filter that includes the entire regime history is a no-op."""
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    baseline_trades, baseline_eq, baseline_curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )

    filtered_trades, filtered_eq, filtered_curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
        regime_history=["trending_up"] * n,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(filtered_trades) == len(baseline_trades)
    assert filtered_eq == pytest.approx(baseline_eq)
    assert filtered_curve == pytest.approx(baseline_curve)


@pytest.mark.unit
def test_simulate_regime_filter_excludes_signal_eval_on_non_matching_bars() -> None:
    """Entire regime history excluded → no trades, equity unchanged."""
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()

    trades, equity, curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
        regime_history=["ranging"] * n,
        regime_filter=frozenset({"trending_up"}),
    )

    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    for v in curve:
        assert v == pytest.approx(100_000.0, abs=1e-9)


@pytest.mark.unit
def test_simulate_regime_filter_open_position_holds_across_non_matching_regimes() -> None:
    """Position opened in matching regime persists across excluded bars.

    First half of bars are trending_up (allows entry), second half is
    ranging (excluded). Strategy enters LONG in trending_up, the LONG
    sits across the ranging bars (no signal eval, just MTM). Position
    survives to forced close at end-of-data.
    """
    n = 60
    closes = _trend_with_noise(100.0, 0.005, n)
    timestamps = [f"t{i}" for i in range(n)]
    params = _params_short_lookback()
    regime_history = ["trending_up"] * 30 + ["ranging"] * 30

    trades, _equity, curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    # Strategy entered (in trending_up) AND survived to data-end.
    assert len(trades) >= 1
    assert trades[0].side == "long"
    assert trades[-1].exit_idx == n - 1  # forced close at end
    assert curve[-1] != pytest.approx(100_000.0)


@pytest.mark.unit
def test_simulate_regime_filter_requires_both_args_or_neither() -> None:
    """Pass BOTH ``regime_filter`` and ``regime_history`` or NEITHER."""
    closes = [100.0] * 30
    timestamps = [f"t{i}" for i in range(30)]
    params = _params_short_lookback()

    with pytest.raises(ValueError, match="must both be provided or both omitted"):
        simulate_tsmom(
            closes,
            timestamps,
            params,
            regime_filter=frozenset({"trending_up"}),
            # regime_history missing
        )

    with pytest.raises(ValueError, match="must both be provided or both omitted"):
        simulate_tsmom(
            closes,
            timestamps,
            params,
            regime_history=["trending_up"] * 30,
            # regime_filter missing
        )


@pytest.mark.unit
def test_simulate_regime_filter_raises_on_mismatched_history_length() -> None:
    """``regime_history`` length must equal ``closes`` length."""
    closes = [100.0] * 30
    timestamps = [f"t{i}" for i in range(30)]
    params = _params_short_lookback()

    with pytest.raises(ValueError, match="regime_history length"):
        simulate_tsmom(
            closes,
            timestamps,
            params,
            regime_history=["trending_up"] * 29,  # off by one
            regime_filter=frozenset({"trending_up"}),
        )
