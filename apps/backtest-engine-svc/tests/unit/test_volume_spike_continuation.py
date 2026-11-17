"""Unit tests for the volume-spike-continuation simulator.

Reference: ``docs/research/2026-05-12-volume-spike-continuation-research.md``
(R3 #2 family). Signal locks:

* vol_pct[t] >= 0.99  (top 1% volume in trailing W bars, EXCLUSIVE of t)
* log_return[t] > 0.005  (current bar is positive by at least 0.5%)
* both must hold at the same bar → enter LONG

Tests use synthetic data with known properties so we can assert exact
algebraic outcomes: hand-built volume + return spikes fire the expected
entries; time-stop and per-leg-stop exits behave deterministically;
the equity-curve accounting identity holds in every cost regime.
Look-ahead bias is checked explicitly because the brief locks the
exclusive window.
"""

from __future__ import annotations

import math

import pytest
from backtest_engine_svc.volume_spike_continuation import (
    VolumeSpikeContinuationParams,
    VolumeSpikeContinuationTrade,
    compute_log_return,
    compute_vol_percentile,
    detect_signal,
    simulate_volume_spike_continuation,
)

# 1h in milliseconds.
_ONE_HOUR_MS = 60 * 60 * 1000


def _times(n: int, start_ms: int = 0) -> list[int]:
    return [start_ms + i * _ONE_HOUR_MS for i in range(n)]


def _small_params(
    *,
    vol_pct_lookback_bars: int = 30,
    vol_pct_min_threshold: float = 0.99,
    log_return_min_threshold: float = 0.005,
    time_stop_bars: int = 12,
    per_leg_stop_pct: float = 0.05,
    position_pct: float = 0.05,
    cooldown_bars: int = 5,
) -> VolumeSpikeContinuationParams:
    """Params with a smaller rolling window for fast unit tests.

    Production v1 default is 720-bar vol lookback, 12-bar time-stop,
    24-bar cooldown. Tests use 30/12/5 for speed.
    """
    return VolumeSpikeContinuationParams(
        vol_pct_lookback_bars=vol_pct_lookback_bars,
        vol_pct_min_threshold=vol_pct_min_threshold,
        log_return_min_threshold=log_return_min_threshold,
        time_stop_bars=time_stop_bars,
        per_leg_stop_pct=per_leg_stop_pct,
        position_pct=position_pct,
        cooldown_bars=cooldown_bars,
    )


# ---------------------------------------------------------------------------
# compute_vol_percentile
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_vol_percentile_returns_none_during_warmup() -> None:
    """t < window → no rolling stats available."""
    vols = [1.0] * 10
    assert compute_vol_percentile(vols, t=5, window=30) is None


@pytest.mark.unit
def test_vol_percentile_basic_known_value() -> None:
    """Window = [1, 2, 3, 4], current = 5 → all-below = 4/4 = 1.0."""
    vols = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert compute_vol_percentile(vols, t=4, window=4) == pytest.approx(1.0)


@pytest.mark.unit
def test_vol_percentile_zero_when_below_all_history() -> None:
    """Window = [10, 20, 30], current = 1 → 0/3 = 0.0."""
    vols = [10.0, 20.0, 30.0, 1.0]
    assert compute_vol_percentile(vols, t=3, window=3) == pytest.approx(0.0)


@pytest.mark.unit
def test_vol_percentile_excludes_current_bar() -> None:
    """Look-ahead-bias regression: current bar must NOT be in its own window.

    If current bar volume = 100 and we naively included it in the
    window of [50, 60, 70, 100], the rank would compute against itself
    and produce a misleading 1.0 (since 100 > 50, 60, 70 — but the
    `< current` check would only catch 3/4). Real exclusive semantics
    here give 3/3 = 1.0 because the window is [50, 60, 70] only.

    Stronger check: if the current bar were the smallest, naive
    inclusion would NOT give 0.0 but exclusive must.
    """
    vols = [50.0, 60.0, 70.0, 100.0, 1.0]
    # At t=4: window is [60, 70, 100] (exclude t=4 itself).
    # current=1 → 0/3 = 0.0 strictly below current.
    result = compute_vol_percentile(vols, t=4, window=3)
    assert result == pytest.approx(0.0)


@pytest.mark.unit
def test_vol_percentile_top_1pct_boundary() -> None:
    """Current strictly above all 99 of 99 history values → 99/99 = 1.0."""
    vols = [float(i) for i in range(1, 100)] + [1000.0]
    assert compute_vol_percentile(vols, t=99, window=99) == pytest.approx(1.0)


@pytest.mark.unit
def test_vol_percentile_equal_values_not_counted_as_below() -> None:
    """Ties are NOT counted as below — fraction is strictly less than."""
    vols = [5.0, 5.0, 5.0, 5.0]
    # At t=3: window is [5, 5, 5] and current = 5.
    # sum(v < 5) = 0 → 0/3 = 0.0
    assert compute_vol_percentile(vols, t=3, window=3) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# compute_log_return
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_log_return_returns_none_at_t_zero() -> None:
    """t=0 has no previous bar."""
    closes = [100.0, 101.0]
    assert compute_log_return(closes, t=0) is None


@pytest.mark.unit
def test_log_return_basic_positive() -> None:
    """log(101 / 100) ≈ 0.00995."""
    closes = [100.0, 101.0]
    r = compute_log_return(closes, t=1)
    assert r is not None
    assert r == pytest.approx(math.log(1.01))


@pytest.mark.unit
def test_log_return_basic_negative() -> None:
    """log(99 / 100) ≈ -0.01005."""
    closes = [100.0, 99.0]
    r = compute_log_return(closes, t=1)
    assert r is not None
    assert r == pytest.approx(math.log(0.99))


@pytest.mark.unit
def test_log_return_returns_none_when_prev_non_positive() -> None:
    """closes[t-1] <= 0 → cannot take log → None."""
    closes = [0.0, 100.0]
    assert compute_log_return(closes, t=1) is None


# ---------------------------------------------------------------------------
# detect_signal — entry conditions
# ---------------------------------------------------------------------------


def _make_clean_series_with_spike_at(
    *,
    n: int,
    spike_idx: int,
    spike_volume: float = 1000.0,
    baseline_volume_base: float = 100.0,
    spike_return: float = 0.01,
    baseline_close: float = 100.0,
) -> tuple[list[float], list[float], list[float], list[float], list[float]]:
    """Build (opens, highs, lows, closes, volumes) with a clean spike at spike_idx.

    - Baseline volume linearly drifts (100, 101, 102, ...) to avoid
      degenerate all-equal percentile-rank.
    - Baseline close is flat at ``baseline_close``.
    - At ``spike_idx``: volume = ``spike_volume`` (top 1%), close jumps
      by ``spike_return`` (e.g. 1%).
    """
    volumes = [baseline_volume_base + i * 1.0 for i in range(n)]
    volumes[spike_idx] = spike_volume

    closes = [baseline_close] * n
    # Apply the spike return at spike_idx; closes[spike_idx-1] stays
    # at baseline so log(c[t]/c[t-1]) = log(1+spike_return).
    closes[spike_idx] = baseline_close * (1.0 + spike_return)

    opens = list(closes)
    highs = list(closes)
    lows = list(closes)
    return opens, highs, lows, closes, volumes


@pytest.mark.unit
def test_detect_signal_fires_on_top_volume_and_positive_return() -> None:
    """Top-1% volume + return > 0.5% at same bar → fires."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 50
    spike_idx = 35
    _, _, _, closes, volumes = _make_clean_series_with_spike_at(
        n=n, spike_idx=spike_idx, spike_volume=1_000_000.0, spike_return=0.01
    )
    assert detect_signal(volumes=volumes, closes=closes, t=spike_idx, params=p) is True


@pytest.mark.unit
def test_detect_signal_does_not_fire_during_warmup() -> None:
    """t < vol_pct_lookback_bars → no rolling stats → False."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 50
    # Spike before warmup completes: spike at t=5 with window=30.
    _, _, _, closes, volumes = _make_clean_series_with_spike_at(
        n=n, spike_idx=5, spike_volume=1_000_000.0, spike_return=0.01
    )
    assert detect_signal(volumes=volumes, closes=closes, t=5, params=p) is False


@pytest.mark.unit
def test_detect_signal_no_fire_without_volume_spike() -> None:
    """High return but no volume spike → no fire.

    Volumes are perfectly flat. ``vol_pct[t] = 0/30 = 0.0`` < 0.99 → fails
    vol threshold even though the return is well above the 0.5% floor.

    NOTE: do NOT use a linearly drifting baseline like ``[100+i]`` because
    a monotonically increasing series puts the current value above ALL
    past values (vol_pct=1.0), which would defeat the "no spike" intent.
    """
    p = _small_params(vol_pct_lookback_bars=30)
    n = 50
    closes = [100.0] * n
    closes[35] = 101.0  # +1% return at t=35
    volumes = [100.0] * n  # perfectly flat — no spike
    assert detect_signal(volumes=volumes, closes=closes, t=35, params=p) is False


@pytest.mark.unit
def test_detect_signal_no_fire_without_positive_return() -> None:
    """Volume spike but flat/down return → no fire (continuation requires up move)."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 50
    # Spike volume at t=35 but close stays flat.
    volumes = [100.0 + i for i in range(n)]
    volumes[35] = 1_000_000.0
    closes = [100.0] * n  # flat closes → r[t] = 0
    assert detect_signal(volumes=volumes, closes=closes, t=35, params=p) is False


@pytest.mark.unit
def test_detect_signal_no_fire_on_volume_spike_with_negative_bar() -> None:
    """Top-1% volume but bar is DOWN → no fire (climax-reversal regime, not continuation)."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 50
    volumes = [100.0 + i for i in range(n)]
    volumes[35] = 1_000_000.0
    closes = [100.0] * n
    closes[35] = 99.0  # -1% return
    assert detect_signal(volumes=volumes, closes=closes, t=35, params=p) is False


@pytest.mark.unit
def test_detect_signal_no_fire_with_marginal_return() -> None:
    """Return = exactly the threshold → strictly-greater check fails."""
    p = _small_params(vol_pct_lookback_bars=30, log_return_min_threshold=0.005)
    n = 50
    volumes = [100.0 + i for i in range(n)]
    volumes[35] = 1_000_000.0
    closes = [100.0] * n
    closes[35] = 100.0 * math.exp(0.005)  # r = exactly 0.005 (not > 0.005)
    assert detect_signal(volumes=volumes, closes=closes, t=35, params=p) is False


@pytest.mark.unit
def test_detect_signal_no_fire_when_vol_pct_below_threshold() -> None:
    """vol_pct just below threshold + good return → no fire."""
    # Threshold 0.99 means current must be > 99% of past values strictly.
    # Construct: 30 baseline volumes where 1 is huge; current is bigger
    # than 28 but not 29.
    p = _small_params(vol_pct_lookback_bars=30)
    volumes = [10.0] * 29 + [10_000.0] + [9_000.0]  # window=[10×29, 10000], current=9000
    # vol_pct[30] = sum(v < 9000 for v in window) / 30 = 29/30 ≈ 0.967 < 0.99
    closes = [100.0] * 30 + [101.0]
    assert detect_signal(volumes=volumes, closes=closes, t=30, params=p) is False


# ---------------------------------------------------------------------------
# Simulator — happy path
# ---------------------------------------------------------------------------


def _build_signal_then_drift_series(
    *,
    n: int,
    spike_idx: int,
    drift_per_bar: float = 0.001,
    spike_return: float = 0.01,
    baseline_close: float = 100.0,
    cost_bps: float = 30.0,
) -> tuple[list[float], list[float], list[float], list[float], list[float]]:
    """Spike at ``spike_idx``, then closes drift upward at ``drift_per_bar``
    per bar (slight up-trend) so the position closes time-stopped with a
    positive net P&L.

    Both the spike return and the drift return are applied RELATIVE TO
    THE PREVIOUS CLOSE. That keeps the bar-to-bar log return well-defined
    (drift_per_bar everywhere except at spike_idx where it is
    spike_return).

    ``drift_per_bar`` must be strictly less than the log-return signal
    threshold (default 0.005) or every bar would fire the signal once
    vol_pct warmup completes.
    """
    _ = cost_bps  # noted in docstring; not used here
    volumes = [100.0 + i for i in range(n)]
    volumes[spike_idx] = 1_000_000.0
    closes: list[float] = [baseline_close]
    for i in range(1, n):
        rate = spike_return if i == spike_idx else drift_per_bar
        closes.append(closes[i - 1] * (1.0 + rate))
    opens = list(closes)
    highs = list(closes)
    lows = list(closes)
    return opens, highs, lows, closes, volumes


@pytest.mark.unit
def test_simulate_opens_long_on_first_clean_spike() -> None:
    """Single spike + positive drift → one long trade, time-stopped."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(trades) == 1
    t0 = trades[0]
    assert t0.side == "long"
    assert t0.entry_idx == spike_idx
    assert t0.exit_idx == spike_idx + p.time_stop_bars
    assert t0.exit_reason == "time_stop"


@pytest.mark.unit
def test_simulate_per_leg_stop_fires_pessimistically() -> None:
    """Adverse move > per_leg_stop_pct → exits AT the stop price, not at close."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10, per_leg_stop_pct=0.05)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.001, spike_return=0.01
    )
    # Force a crash 3 bars after entry: closes drop 10% below entry.
    entry_price = closes[spike_idx]
    crash_idx = spike_idx + 3
    closes[crash_idx] = entry_price * 0.85  # well below the 5% stop
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(trades) == 1
    t0 = trades[0]
    assert t0.exit_idx == crash_idx
    assert t0.exit_reason == "per_leg_stop"
    # Exit price is the stop level, NOT the (worse) close.
    stop_level = entry_price * (1.0 - p.per_leg_stop_pct)
    assert t0.exit_price == pytest.approx(stop_level)


@pytest.mark.unit
def test_simulate_cooldown_blocks_immediate_re_entry() -> None:
    """After exit, no new trade for cooldown_bars even if signal fires again."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=5, cooldown_bars=10)
    n = 80
    spike1 = 35
    # Build series with two spikes; the second is well within cooldown.
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike1, drift_per_bar=0.001, spike_return=0.01
    )
    # Second spike at exit+3 (well within 10-bar cooldown).
    spike2 = spike1 + p.time_stop_bars + 3  # = 43
    volumes[spike2] = 1_000_000.0
    closes[spike2] = closes[spike2 - 1] * 1.01  # also positive return
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    # Only the FIRST signal opens a trade; cooldown blocks the second.
    assert len(trades) == 1
    assert trades[0].entry_idx == spike1


@pytest.mark.unit
def test_simulate_re_entry_after_cooldown_clears() -> None:
    """If second signal fires AFTER cooldown completes → second trade opens."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=5, cooldown_bars=5)
    n = 80
    spike1 = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike1, drift_per_bar=0.001, spike_return=0.01
    )
    # First trade exits at 35+5 = 40. Cooldown 5 bars covers 41-45.
    # Second spike at 50 — past cooldown.
    # Make spike2 STRICTLY larger than spike1 so spike1 (still in the
    # 30-bar window at t=50) does not tie with spike2. Ties are not
    # counted as below, so equal volumes would give vol_pct=29/30 < 0.99.
    spike2 = 50
    volumes[spike2] = 2_000_000.0  # > spike1's 1_000_000.0
    closes[spike2] = closes[spike2 - 1] * 1.01
    # And recompute prices after spike2 with drift so subsequent bars don't fire stop.
    for i in range(spike2 + 1, n):
        closes[i] = closes[i - 1] * 1.001

    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(trades) == 2
    assert trades[0].entry_idx == spike1
    assert trades[1].entry_idx == spike2


@pytest.mark.unit
def test_simulate_end_of_series_force_closes_open_position() -> None:
    """Position open at last bar → force-close at the final close."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=100)
    n = 40
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.001, spike_return=0.01
    )
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(trades) == 1
    assert trades[0].exit_idx == n - 1
    assert trades[0].exit_reason == "end_of_series"


@pytest.mark.unit
def test_simulate_empty_series_returns_empty_results() -> None:
    """Zero-length input → zero trades, capital unchanged, empty curve."""
    p = _small_params()
    trades, final_equity, curve = simulate_volume_spike_continuation(
        opens=[],
        highs=[],
        lows=[],
        closes=[],
        volumes=[],
        candle_close_times_ms=[],
        params=p,
        initial_capital=50_000.0,
    )
    assert trades == []
    assert final_equity == 50_000.0
    assert curve == []


@pytest.mark.unit
def test_simulate_no_trades_when_warmup_insufficient() -> None:
    """Series shorter than warmup → no signals, capital unchanged."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 20  # below warmup
    closes = [100.0 + i * 0.01 for i in range(n)]
    volumes = [100.0 + i for i in range(n)]
    trades, final_equity, _ = simulate_volume_spike_continuation(
        opens=list(closes),
        highs=list(closes),
        lows=list(closes),
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert trades == []
    assert final_equity == 100_000.0


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_validates_input_lengths() -> None:
    """Mismatched series lengths → ValueError with descriptive message."""
    p = _small_params()
    with pytest.raises(ValueError, match="opens length"):
        simulate_volume_spike_continuation(
            opens=[1.0, 2.0],  # length 2
            highs=[1.0, 2.0, 3.0],
            lows=[1.0, 2.0, 3.0],
            closes=[1.0, 2.0, 3.0],
            volumes=[100.0, 100.0, 100.0],
            candle_close_times_ms=_times(3),
            params=p,
        )


@pytest.mark.unit
def test_simulate_validates_regime_filter_contract_partial() -> None:
    """regime_filter without regime_history → ValueError."""
    p = _small_params()
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        simulate_volume_spike_continuation(
            opens=[1.0],
            highs=[1.0],
            lows=[1.0],
            closes=[1.0],
            volumes=[1.0],
            candle_close_times_ms=[0],
            params=p,
            regime_filter=frozenset({"trend"}),
            regime_history=None,
        )


@pytest.mark.unit
def test_simulate_validates_regime_history_length() -> None:
    """regime_history length must equal closes length."""
    p = _small_params()
    with pytest.raises(ValueError, match="regime_history length"):
        simulate_volume_spike_continuation(
            opens=[1.0, 2.0],
            highs=[1.0, 2.0],
            lows=[1.0, 2.0],
            closes=[1.0, 2.0],
            volumes=[1.0, 2.0],
            candle_close_times_ms=_times(2),
            params=p,
            regime_filter=frozenset({"trend"}),
            regime_history=["trend"],  # wrong length
        )


# ---------------------------------------------------------------------------
# Regime gating
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_skips_signal_when_regime_filter_excludes() -> None:
    """Signal fires but regime not in allowed set → no trade."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    # Regime is "range" at the spike bar; filter is {trend}.
    regimes = ["range"] * n
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
        regime_history=regimes,
        regime_filter=frozenset({"trend"}),
    )
    assert trades == []


@pytest.mark.unit
def test_simulate_takes_signal_when_regime_filter_allows() -> None:
    """Signal fires AND regime in allowed set → trade opens."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    regimes = ["range"] * n
    regimes[spike_idx] = "trend"
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
        regime_history=regimes,
        regime_filter=frozenset({"trend"}),
    )
    assert len(trades) == 1


# ---------------------------------------------------------------------------
# Cost + P&L accounting identity
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_total_pnl_equals_direction_minus_costs() -> None:
    """For every trade: total_pnl == direction_pnl - 2*notional*cost_rate."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    slippage_bps = 5.0
    fee_bps = 10.0
    cost_rate = (slippage_bps + fee_bps) / 10_000.0
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
        slippage_bps=slippage_bps,
        fee_rate_bps=fee_bps,
    )
    assert len(trades) == 1
    tr = trades[0]
    expected_costs = (tr.entry_price + tr.exit_price) * tr.quantity * cost_rate
    expected_total = tr.direction_pnl - expected_costs
    assert tr.total_pnl == pytest.approx(expected_total)


@pytest.mark.unit
def test_zero_costs_match_direction_pnl_exactly() -> None:
    """At slippage=0 fee=0, total_pnl == direction_pnl."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    assert len(trades) == 1
    assert trades[0].total_pnl == pytest.approx(trades[0].direction_pnl)


@pytest.mark.unit
def test_equity_curve_length_matches_input() -> None:
    """equity_curve has same length as input series."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 40
    closes = [100.0 + i * 0.001 for i in range(n)]
    volumes = [100.0 + i for i in range(n)]
    _, _, curve = simulate_volume_spike_continuation(
        opens=list(closes),
        highs=list(closes),
        lows=list(closes),
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(curve) == n


@pytest.mark.unit
def test_equity_curve_unchanged_when_no_trades_fire() -> None:
    """No signals → curve flat at initial_capital."""
    p = _small_params(vol_pct_lookback_bars=30)
    n = 40
    closes = [100.0] * n
    volumes = [100.0 + i for i in range(n)]
    _, _, curve = simulate_volume_spike_continuation(
        opens=list(closes),
        highs=list(closes),
        lows=list(closes),
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=50_000.0,
    )
    assert curve == [50_000.0] * n


@pytest.mark.unit
def test_position_sizing_uses_position_pct_of_equity() -> None:
    """Trade notional = equity * position_pct at entry."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10, position_pct=0.10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    initial_capital = 100_000.0
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=initial_capital,
    )
    assert len(trades) == 1
    tr = trades[0]
    expected_notional = initial_capital * 0.10
    actual_notional = tr.entry_price * tr.quantity
    assert actual_notional == pytest.approx(expected_notional)


# ---------------------------------------------------------------------------
# Frozen-dataclass invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_params_dataclass_is_frozen() -> None:
    """VolumeSpikeContinuationParams must be immutable."""
    p = VolumeSpikeContinuationParams()
    with pytest.raises((AttributeError, Exception)):  # FrozenInstanceError
        p.vol_pct_lookback_bars = 100  # type: ignore[misc]


@pytest.mark.unit
def test_trade_dataclass_is_frozen() -> None:
    """VolumeSpikeContinuationTrade must be immutable."""
    tr = VolumeSpikeContinuationTrade(
        side="long",
        entry_idx=10,
        exit_idx=22,
        entry_price=100.0,
        exit_price=101.0,
        quantity=50.0,
        direction_pnl=50.0,
        total_pnl=49.0,
        exit_reason="time_stop",
        entry_vol_pct=0.995,
        entry_log_return=0.007,
    )
    with pytest.raises((AttributeError, Exception)):  # FrozenInstanceError
        tr.exit_price = 200.0  # type: ignore[misc]


@pytest.mark.unit
def test_params_defaults_match_brief_v1_lock() -> None:
    """Defaults must match the brief §3 LOCKED v1 values."""
    p = VolumeSpikeContinuationParams()
    assert p.vol_pct_lookback_bars == 720
    assert p.vol_pct_min_threshold == 0.99
    assert p.log_return_min_threshold == 0.005
    assert p.time_stop_bars == 12
    assert p.per_leg_stop_pct == 0.05
    assert p.position_pct == 0.05
    assert p.cooldown_bars == 24


# ---------------------------------------------------------------------------
# Exit-reason precedence: per_leg_stop wins on same-bar collision
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_per_leg_stop_wins_over_time_stop_on_same_bar() -> None:
    """When both stops would trigger at the same bar, per-leg-stop wins
    (pessimistic ordering — close at the worse price).
    """
    p = _small_params(
        vol_pct_lookback_bars=30,
        time_stop_bars=5,
        per_leg_stop_pct=0.05,
    )
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.001, spike_return=0.01
    )
    # At time-stop bar (spike+5), make the close drop 10% below entry.
    entry_price = closes[spike_idx]
    same_bar = spike_idx + p.time_stop_bars  # = 40
    closes[same_bar] = entry_price * 0.85
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(trades) == 1
    assert trades[0].exit_idx == same_bar
    assert trades[0].exit_reason == "per_leg_stop"
    # Exit at the stop level, not at the (worse) close.
    assert trades[0].exit_price == pytest.approx(entry_price * (1.0 - p.per_leg_stop_pct))


# ---------------------------------------------------------------------------
# Look-ahead-bias regression
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_no_lookahead_bias_in_vol_pct_window() -> None:
    """compute_vol_percentile must NOT include current bar in its own window.

    Construction: 30 zero-volume bars then current = 1.0. Naive
    inclusive window would include current in the percentile, giving
    something other than 1.0. Exclusive window gives a clean 1.0.
    """
    vols = [0.0] * 30 + [1.0]
    assert compute_vol_percentile(vols, t=30, window=30) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Entry-stats round-trip
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_trade_records_entry_vol_pct_and_log_return() -> None:
    """Trade carries the entry-bar's vol_pct and log_return for analysis."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
    )
    assert len(trades) == 1
    tr = trades[0]
    assert tr.entry_vol_pct >= 0.99
    assert tr.entry_log_return > 0.005


# ---------------------------------------------------------------------------
# Equity progression
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_final_equity_equals_initial_plus_total_pnl_sum() -> None:
    """final_equity == initial_capital + sum(total_pnl over all trades)."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=8, cooldown_bars=2)
    n = 80
    # Two spikes — first one + drift, then re-spike outside cooldown.
    spike1 = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike1, drift_per_bar=0.001, spike_return=0.01
    )
    spike2 = spike1 + p.time_stop_bars + p.cooldown_bars + 2  # outside cooldown
    volumes[spike2] = 1_000_000.0
    closes[spike2] = closes[spike2 - 1] * 1.01
    for i in range(spike2 + 1, n):
        closes[i] = closes[i - 1] * 1.001
    initial_capital = 100_000.0
    trades, final_equity, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=initial_capital,
    )
    assert len(trades) >= 1
    total_pnl_sum = sum(tr.total_pnl for tr in trades)
    assert final_equity == pytest.approx(initial_capital + total_pnl_sum)


# ---------------------------------------------------------------------------
# Cost-rate scaling sanity check
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_higher_cost_rate_produces_lower_net_pnl() -> None:
    """Increasing cost_rate → lower total_pnl on the same gross trade."""
    p = _small_params(vol_pct_lookback_bars=30, time_stop_bars=10)
    n = 60
    spike_idx = 35
    opens, highs, lows, closes, volumes = _build_signal_then_drift_series(
        n=n, spike_idx=spike_idx, drift_per_bar=0.002, spike_return=0.01
    )
    low_cost_trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    high_cost_trades, _, _ = simulate_volume_spike_continuation(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=p,
        initial_capital=100_000.0,
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    assert len(low_cost_trades) == 1
    assert len(high_cost_trades) == 1
    assert low_cost_trades[0].total_pnl > high_cost_trades[0].total_pnl
