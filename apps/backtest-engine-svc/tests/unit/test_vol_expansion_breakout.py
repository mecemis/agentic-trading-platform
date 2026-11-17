"""Unit tests for the volume-expansion-breakout simulator.

Reference: ``docs/research/2026-05-11-vol-expansion-breakout-research.md``
(Phase 3 R3-approved family). Signal locks:
* Prior bar's volume percentile < 0.30 (rolling 720h, exclusive of t)
* Current bar's volume percentile > 0.90
* close > max(high[t-20:t-1])  → enter LONG

Tests use synthetic data with known properties so we can assert exact
algebraic outcomes: hand-built volume-then-price compressions fire the
expected entries; time-stop and per-leg-stop exits behave
deterministically; the equity-curve accounting identity holds in every
cost regime. Look-ahead bias is checked explicitly because the brief
locks the exclusive window.
"""

from __future__ import annotations

import pytest
from backtest_engine_svc.vol_expansion_breakout import (
    VolExpansionBreakoutParams,
    VolExpansionBreakoutTrade,
    compute_vol_percentile,
    detect_signal,
    rolling_max_high,
    simulate_vol_expansion_breakout,
)

# 1h in milliseconds.
_ONE_HOUR_MS = 60 * 60 * 1000


def _times(n: int, start_ms: int = 0) -> list[int]:
    return [start_ms + i * _ONE_HOUR_MS for i in range(n)]


def _small_params(
    *,
    vol_pct_lookback_bars: int = 30,
    compression_pct_threshold: float = 0.30,
    expansion_pct_threshold: float = 0.90,
    breakout_lookback_bars: int = 10,
    time_stop_bars: int = 20,
    per_leg_stop_pct: float = 0.05,
    position_pct: float = 0.05,
    cooldown_bars: int = 5,
) -> VolExpansionBreakoutParams:
    """Params with a smaller rolling window for fast unit tests.

    Production v1 default is 720-bar vol lookback, 20-bar breakout,
    72-bar time-stop. Tests use 30/10/20.
    """
    return VolExpansionBreakoutParams(
        vol_pct_lookback_bars=vol_pct_lookback_bars,
        compression_pct_threshold=compression_pct_threshold,
        expansion_pct_threshold=expansion_pct_threshold,
        breakout_lookback_bars=breakout_lookback_bars,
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
def test_vol_percentile_window_excludes_current_bar() -> None:
    """A spike at bar t must not lift its own percentile rank to 1.0
    artificially. With exclusive window of all-1.0 baseline, a spike's
    rank == 1.0 because 100% of history is strictly below it.
    """
    vols = [1.0] * 10 + [1000.0]  # spike at t=10
    pct = compute_vol_percentile(vols, t=10, window=10)
    assert pct == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# rolling_max_high
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_rolling_max_high_excludes_current_bar() -> None:
    """The current bar's own high must not be the rolling max."""
    highs = [100.0, 105.0, 110.0, 95.0]
    # At t=3, window=2 → highs[1:3] = [105, 110] → max=110
    assert rolling_max_high(highs, t=3, n=2) == pytest.approx(110.0)


@pytest.mark.unit
def test_rolling_max_high_warmup_returns_none() -> None:
    highs = [100.0, 105.0]
    assert rolling_max_high(highs, t=1, n=5) is None


# ---------------------------------------------------------------------------
# detect_signal — pure helper
# ---------------------------------------------------------------------------


def _build_compress_then_expand(
    n: int = 80,
    compress_start: int = 5,
    compress_len: int = 30,
    fire_idx: int = 35,
) -> tuple[list[float], list[float], list[float], list[float], list[float]]:
    """Build OHLCV with:
    - Baseline volume = 100 (with tiny noise) for n bars.
    - compress_start..compress_start+compress_len-1: volume = 10 (compression).
    - fire_idx: volume = 1000 (huge spike) AND close jumps to +10%.
    - fire_idx-1 MUST be a compression bar (so vol_pct_prev is low).

    Returns (opens, highs, lows, closes, volumes).

    Defaults sized so vol_pct_lookback=30 has sufficient warmup at fire_idx=35
    (t=35 >= window=30; t-1=34 is still in compression segment that ends at
    bar 34 inclusive when compress_len=30).
    """
    closes = [100.0] * n
    # Baseline volumes around 100 with tiny noise so the rolling std isn't
    # degenerate. Three-cycle noise — values 100.1, 99.9, 100.0.
    volumes = [100.0 + 0.1 * (1.0 if i % 3 == 0 else -1.0 if i % 3 == 1 else 0.0) for i in range(n)]
    # Compression segment: ALL equal to 10.0 (no noise) — so when ranking
    # a compression bar, no other compression bar is strictly below it,
    # giving pct rank near 0. Baseline (~100) is well above so doesn't
    # affect the "strictly below" count.
    for i in range(compress_start, min(compress_start + compress_len, n)):
        volumes[i] = 10.0
    # At fire_idx: surge volume + price jump.
    volumes[fire_idx] = 1000.0
    closes[fire_idx] = 110.0  # +10% jump → above 100 baseline
    # Build OHLC with small intra-bar range.
    opens = [c for c in closes]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    return opens, highs, lows, closes, volumes


@pytest.mark.unit
def test_detect_signal_fires_on_clean_compress_expand_pattern() -> None:
    """Compression bars (vol pct < 0.30) followed by expansion (vol pct
    > 0.90) AND close above 10-bar high → signal True."""
    _, highs, _, closes, volumes = _build_compress_then_expand()
    params = _small_params(
        vol_pct_lookback_bars=30,
        compression_pct_threshold=0.30,
        expansion_pct_threshold=0.90,
        breakout_lookback_bars=10,
    )
    assert detect_signal(volumes=volumes, highs=highs, closes=closes, t=35, params=params)


@pytest.mark.unit
def test_detect_signal_no_fire_during_warmup() -> None:
    _, highs, _, closes, volumes = _build_compress_then_expand()
    params = _small_params(vol_pct_lookback_bars=30)
    assert not detect_signal(volumes=volumes, highs=highs, closes=closes, t=5, params=params)


@pytest.mark.unit
def test_detect_signal_no_fire_without_compression() -> None:
    """Volume surge but prior bar wasn't in compression regime → no fire.

    Baseline volumes have linear drift (no compression) so the prior bar's
    percentile rank lands mid-distribution rather than degenerate-zero.
    """
    n = 80
    closes = [100.0] * n
    # Linearly drifting baseline: 100 + i — no compression, prior bar lands
    # at the top of its lookback window's prior values → pct ~ 1.0.
    volumes = [100.0 + i for i in range(n)]
    volumes[35] = 100000.0  # volume surge but no compression before
    closes[35] = 110.0
    highs = [c * 1.001 for c in closes]
    params = _small_params(vol_pct_lookback_bars=30)
    assert not detect_signal(volumes=volumes, highs=highs, closes=closes, t=35, params=params)


@pytest.mark.unit
def test_detect_signal_no_fire_without_breakout() -> None:
    """Compression + expansion volume but close stays inside range → no fire.

    The helper's baseline highs are ``close * 1.001`` ≈ 100.1; to fail the
    breakout filter the current close must be BELOW max(highs[t-10:t]).
    """
    _, highs, _, closes, volumes = _build_compress_then_expand()
    # Override close to stay well inside the prior 10-bar high range.
    # Compression bars have closes == 100.0 (highs ≈ 100.1). The breakout
    # filter requires `close > max(highs[t-10:t])` so close <= 100.1 fails.
    closes[35] = 100.05
    highs[35] = 100.06
    params = _small_params(vol_pct_lookback_bars=30)
    assert not detect_signal(volumes=volumes, highs=highs, closes=closes, t=35, params=params)


@pytest.mark.unit
def test_detect_signal_no_fire_without_expansion() -> None:
    """Compression bar followed by modest-volume breakout → no expansion → no fire.

    Current bar's volume == compression value → pct rank == 0 in the
    rolling window (no strictly-below entries) → fails > 0.90 filter.
    Close-jump (still > 10-bar high) is irrelevant when expansion fails.
    """
    _, highs, _, closes, volumes = _build_compress_then_expand()
    # Same volume as compression bars → pct rank stays at 0.
    volumes[35] = 10.0
    params = _small_params(vol_pct_lookback_bars=30)
    assert not detect_signal(volumes=volumes, highs=highs, closes=closes, t=35, params=params)


# ---------------------------------------------------------------------------
# Simulator — input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_empty_input_returns_empty() -> None:
    trades, equity, curve = simulate_vol_expansion_breakout(
        opens=[],
        highs=[],
        lows=[],
        closes=[],
        volumes=[],
        candle_close_times_ms=[],
        params=_small_params(),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert curve == []


@pytest.mark.unit
def test_simulate_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="opens length"):
        simulate_vol_expansion_breakout(
            opens=[1.0, 2.0],
            highs=[1.0, 2.0, 3.0],  # mismatched
            lows=[1.0, 2.0, 3.0],
            closes=[1.0, 2.0, 3.0],
            volumes=[1.0, 2.0, 3.0],
            candle_close_times_ms=_times(3),
            params=_small_params(),
        )


@pytest.mark.unit
def test_simulate_regime_contract_partial_raises() -> None:
    _, highs, lows, closes, volumes = _build_compress_then_expand()
    with pytest.raises(ValueError, match="regime"):
        simulate_vol_expansion_breakout(
            opens=closes,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            candle_close_times_ms=_times(len(closes)),
            params=_small_params(),
            regime_filter=frozenset({"breakout"}),
            regime_history=None,  # partial!
        )


@pytest.mark.unit
def test_simulate_regime_history_length_mismatch_raises() -> None:
    _, highs, lows, closes, volumes = _build_compress_then_expand()
    with pytest.raises(ValueError, match="regime_history length"):
        simulate_vol_expansion_breakout(
            opens=closes,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            candle_close_times_ms=_times(len(closes)),
            params=_small_params(),
            regime_filter=frozenset({"breakout"}),
            regime_history=["breakout"] * 10,  # too short
        )


@pytest.mark.unit
def test_simulate_no_trades_when_warmup_insufficient() -> None:
    """If n_bars <= warmup, no signal can fire."""
    n = 20
    # Below the simulator's warmup (vol_pct_lookback=30) so no signal CAN fire.
    closes = [100.0] * n
    volumes = [100.0] * n
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, equity, curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(vol_pct_lookback_bars=30),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert len(curve) == n


# ---------------------------------------------------------------------------
# Simulator — entry semantics
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_opens_long_on_clean_signal() -> None:
    """A clean compress→expand→breakout fires exactly one long entry."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # After fire, hold prices roughly flat so no early per-leg stop.
    for j in range(36, n):
        closes[j] = closes[35] * (1.0 + 0.001 * (1.0 if j % 2 == 0 else -1.0))
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            vol_pct_lookback_bars=30,
            time_stop_bars=20,
            per_leg_stop_pct=0.50,  # very wide → won't trigger
        ),
    )
    assert len(trades) == 1
    assert trades[0].side == "long"
    assert trades[0].entry_idx == 35
    assert trades[0].quantity > 0
    # Entry price = closes[35] = 110 (from the helper).
    assert trades[0].entry_price == pytest.approx(110.0)
    # Entry-side stats captured.
    assert trades[0].entry_vol_pct > 0.90
    assert trades[0].entry_vol_pct_prev < 0.30


@pytest.mark.unit
def test_simulate_no_short_signals_ever() -> None:
    """V1 is LONG-only. Even on a clean down-side signal, no shorts fire."""
    n = 80
    # Build a clean "down" pattern (mirror image) → should NOT fire.
    closes = [100.0] * n
    volumes = [100.0] * n
    for i in range(5, 30):
        volumes[i] = 10.0
    volumes[30] = 500.0
    closes[30] = 90.0  # -10% drop, would be short signal in symmetric design
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(vol_pct_lookback_bars=30),
    )
    # No short trade exists in v1.
    assert all(t.side == "long" for t in trades)


# ---------------------------------------------------------------------------
# Simulator — exit semantics
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_exit_time_stop() -> None:
    """Position held with flat price for time_stop_bars → time_stop exit."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # Hold price flat after fire (no adverse move).
    for j in range(36, n):
        closes[j] = closes[35]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=20,
            per_leg_stop_pct=0.50,  # never triggers
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "time_stop"
    assert first.exit_idx == first.entry_idx + 20


@pytest.mark.unit
def test_simulate_exit_per_leg_stop() -> None:
    """Entry then close drops 8% on the next bar → per_leg_stop exit."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    entry_close = closes[35]
    # Force a brutal crash on bar 36.
    closes[36] = entry_close * 0.90  # -10% adverse
    for j in range(37, n):
        closes[j] = closes[36]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=200,
            per_leg_stop_pct=0.05,
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "per_leg_stop"
    # Exit price = stop level = entry × 0.95
    expected = entry_close * 0.95
    assert first.exit_price == pytest.approx(expected, rel=1e-9)


@pytest.mark.unit
def test_simulate_exit_end_of_series() -> None:
    """Position open at last bar with no exit conditions met → end_of_series."""
    n = 50
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # Hold prices flat to avoid per-leg stop. Time stop wider than series.
    for j in range(36, n):
        closes[j] = closes[35]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=200,  # much longer than remaining bars
            per_leg_stop_pct=0.50,
        ),
    )
    if trades:
        last = trades[-1]
        assert last.exit_reason == "end_of_series"
        assert last.exit_idx == n - 1


@pytest.mark.unit
def test_simulate_pessimistic_per_leg_wins_over_time_stop() -> None:
    """Both per-leg stop AND time-stop fire on the same bar → per-leg wins."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    entry_close = closes[35]
    # At entry_idx + 20 (time stop boundary), crash 10% so per-leg also fires.
    crash_bar = 35 + 20
    for j in range(36, crash_bar):
        closes[j] = entry_close  # flat
    closes[crash_bar] = entry_close * 0.90  # crash exactly at time-stop bar
    for j in range(crash_bar + 1, n):
        closes[j] = closes[crash_bar]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=20,
            per_leg_stop_pct=0.05,
        ),
    )
    assert len(trades) >= 1
    assert trades[0].exit_reason == "per_leg_stop"


# ---------------------------------------------------------------------------
# Simulator — cooldown
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_cooldown_blocks_immediate_re_entry() -> None:
    """After a trade closes, the next signal within cooldown_bars is ignored."""
    n = 120
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # Hold prices flat through time-stop exit at bar 35+20=55.
    for j in range(36, n):
        closes[j] = closes[35]
    # Inject a SECOND compress→expand right after exit (still in cooldown).
    for i in range(57, 80):
        volumes[i] = 10.0
    volumes[80] = 500.0
    closes[80] = closes[35] * 1.10
    # Fill rest with flat prices.
    for j in range(81, n):
        closes[j] = closes[80]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=20,
            per_leg_stop_pct=0.50,
            cooldown_bars=30,  # cooldown blocks the second signal
        ),
    )
    # At most one trade should fire even though two signals exist.
    # First trade ends at bar 55, cooldown extends to bar 85 → blocks signal at 80.
    if len(trades) >= 2:
        gap = trades[1].entry_idx - trades[0].exit_idx
        assert gap >= 30, f"second trade fired {gap} bars after first; cooldown=30"


@pytest.mark.unit
def test_simulate_does_not_pyramid_concurrent_signals() -> None:
    """While a position is open, a second signal must not stack another."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # Force a SECOND signal at bar 50 (while first is still open).
    for i in range(40, 50):
        volumes[i] = 10.0
    volumes[50] = 500.0
    closes[50] = closes[35] * 1.20
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=100,  # first trade holds through bar 50
            per_leg_stop_pct=0.50,
        ),
    )
    for i in range(len(trades) - 1):
        assert trades[i].exit_idx <= trades[i + 1].entry_idx


# ---------------------------------------------------------------------------
# Simulator — regime filter
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_regime_filter_blocks_entry() -> None:
    """When the regime filter excludes every bar, no trades fire."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    regime_history = ["ranging"] * n
    trades, _equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(),
        regime_filter=frozenset({"breakout"}),
        regime_history=regime_history,
    )
    assert trades == []


@pytest.mark.unit
def test_simulate_regime_filter_admits_entry() -> None:
    """When the regime filter matches every bar, equals the no-filter baseline."""
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # Hold flat after fire.
    for j in range(36, n):
        closes[j] = closes[35]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    regime_history = ["breakout"] * n
    baseline_trades, baseline_eq, _ = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=20,
            per_leg_stop_pct=0.50,
        ),
    )
    filtered_trades, filtered_eq, _ = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=20,
            per_leg_stop_pct=0.50,
        ),
        regime_filter=frozenset({"breakout"}),
        regime_history=regime_history,
    )
    assert len(filtered_trades) == len(baseline_trades)
    assert filtered_eq == pytest.approx(baseline_eq, abs=1e-6)


# ---------------------------------------------------------------------------
# Simulator — accounting invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_equity_curve_length_matches_closes() -> None:
    n = 80
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n)
    _trades, _eq, curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(),
    )
    assert len(curve) == n


@pytest.mark.unit
def test_simulate_accounting_identity_holds() -> None:
    """final_equity == initial_capital + sum(total_pnl)."""
    n = 100
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    # Mix up prices so we get a non-trivial trade.
    for j in range(36, n):
        closes[j] = closes[35] * (1.0 + 0.0005 * (j - 35))  # slow drift up
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, equity, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(
            time_stop_bars=20,
            per_leg_stop_pct=0.50,
        ),
        slippage_bps=5.0,
        fee_rate_bps=10.0,
    )
    expected = 100_000.0 + sum(t.total_pnl for t in trades)
    assert equity == pytest.approx(expected, rel=1e-9, abs=1e-6)


@pytest.mark.unit
def test_simulate_costs_reduce_pnl() -> None:
    """Higher slippage + fees strictly reduce per-trade total_pnl."""
    n = 100
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    for j in range(36, n):
        closes[j] = closes[35] * (1.0 + 0.0005 * (j - 35))
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    params = _small_params(time_stop_bars=20, per_leg_stop_pct=0.50)
    cheap, _e1, _ = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive, _e2, _ = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=params,
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    assert len(cheap) == len(expensive)
    for c, e in zip(cheap, expensive, strict=True):
        assert c.direction_pnl == pytest.approx(e.direction_pnl, rel=1e-9)
        assert e.total_pnl < c.total_pnl


@pytest.mark.unit
def test_simulate_trade_fields_consistent() -> None:
    n = 100
    _, highs, lows, closes, volumes = _build_compress_then_expand(n=n, fire_idx=35)
    for j in range(36, n):
        closes[j] = closes[35]
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    trades, _eq, _curve = simulate_vol_expansion_breakout(
        opens=closes,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_times(n),
        params=_small_params(time_stop_bars=20, per_leg_stop_pct=0.50),
    )
    for t in trades:
        assert isinstance(t, VolExpansionBreakoutTrade)
        assert t.side == "long"
        assert t.exit_idx > t.entry_idx
        assert t.entry_price > 0
        assert t.exit_price > 0
        assert t.quantity > 0
        assert t.exit_reason in (
            "time_stop",
            "per_leg_stop",
            "end_of_series",
        )
        # entry stats sane
        assert 0.0 <= t.entry_vol_pct_prev <= 1.0
        assert 0.0 <= t.entry_vol_pct <= 1.0
