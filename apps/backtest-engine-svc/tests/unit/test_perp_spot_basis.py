"""Unit tests for the perp-vs-spot basis simulator.

Reference: ``docs/research/2026-05-11-perp-spot-basis-research.md``
(Phase 3 Family 2). Signal locks: 1-week (168-bar) rolling z-score of
``(perp - spot) / spot``, long-spot+short-perp entry on z > +2.0, exit
on z < 0.5 OR 168-bar time stop OR 3% per-leg adverse move.

Tests use synthetic data with known properties so we can assert exact
algebraic outcomes: hand-built basis spikes fire the expected entry,
all three exit reasons fire deterministically, and the equity-curve
accounting identity holds in every cost regime. Look-ahead bias is
checked explicitly because the brief locks the exclusive window
(``[t-W : t]``).
"""

from __future__ import annotations

import pytest
from backtest_engine_svc.perp_spot_basis import (
    PerpSpotBasisParams,
    PerpSpotBasisTrade,
    compute_basis,
    compute_basis_zscore,
    simulate_perp_spot_basis,
)

# ---------------------------------------------------------------------------
# Synthetic data helpers
# ---------------------------------------------------------------------------

# 1 hour in milliseconds — base candle cadence for Family 2.
_ONE_HOUR_MS = 60 * 60 * 1000


def _times(n: int, start_ms: int = 0) -> list[int]:
    """``n`` evenly-spaced 1h candle close times."""
    return [start_ms + i * _ONE_HOUR_MS for i in range(n)]


def _small_params(
    *,
    rolling_window_bars: int = 20,
    entry_z: float = 2.0,
    exit_z: float = 0.5,
    time_stop_bars: int = 50,
    per_leg_stop_pct: float = 0.03,
    position_pct: float = 0.05,
    cooldown_bars: int = 5,
) -> PerpSpotBasisParams:
    """Params with a smaller rolling window for fast unit tests.

    Production v1 default is 168 bars; tests use 20 to keep synthetic
    series short. Cooldown also reduced from 24 to 5.
    """
    return PerpSpotBasisParams(
        rolling_window_bars=rolling_window_bars,
        entry_z=entry_z,
        exit_z=exit_z,
        time_stop_bars=time_stop_bars,
        per_leg_stop_pct=per_leg_stop_pct,
        position_pct=position_pct,
        cooldown_bars=cooldown_bars,
    )


def _noisy_basis_series(
    n: int = 40,
    *,
    spot_price: float = 100.0,
    basis_noise: float = 0.0005,
) -> tuple[list[float], list[float]]:
    """Build perp+spot series with small ±basis_noise basis fluctuations.

    Spot is held flat; perp moves slightly above/below spot. Designed to
    produce non-zero rolling std without firing extreme z-scores.
    """
    spots = [spot_price] * n
    perps: list[float] = []
    for i in range(n):
        # Alternating ±basis_noise. Even bars = perp above spot.
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(spot_price * (1.0 + basis_noise * sign))
    return perps, spots


# ---------------------------------------------------------------------------
# compute_basis
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_compute_basis_positive_spread() -> None:
    """Perp above spot → positive basis."""
    b = compute_basis(perp_close=100.5, spot_close=100.0)
    assert b == pytest.approx(0.005, abs=1e-12)


@pytest.mark.unit
def test_compute_basis_negative_spread() -> None:
    """Perp below spot → negative basis."""
    b = compute_basis(perp_close=99.5, spot_close=100.0)
    assert b == pytest.approx(-0.005, abs=1e-12)


@pytest.mark.unit
def test_compute_basis_zero_spot_returns_none() -> None:
    """Degenerate spot price → None (avoid div-by-zero)."""
    assert compute_basis(perp_close=100.0, spot_close=0.0) is None
    assert compute_basis(perp_close=100.0, spot_close=-1.0) is None


# ---------------------------------------------------------------------------
# compute_basis_zscore (look-ahead-bias check)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_zscore_returns_none_during_warmup() -> None:
    """t < window → no rolling stats."""
    perps, spots = _noisy_basis_series(n=30)
    z = compute_basis_zscore(perps, spots, t=5, window=20)
    assert z is None


@pytest.mark.unit
def test_zscore_returns_none_when_window_std_zero() -> None:
    """Constant basis in the window → std=0 → None."""
    n = 30
    spots = [100.0] * n
    perps = [100.5] * n  # constant +0.005 basis
    z = compute_basis_zscore(perps, spots, t=29, window=20)
    assert z is None


@pytest.mark.unit
def test_zscore_window_excludes_current_bar() -> None:
    """Window is ``[t-W, t-1]`` — current bar must not normalise itself.

    Build a quiet basis history then a big spike at t. If the window
    were INCLUSIVE of t, that spike would dominate its own std and the
    resulting z would be small (~1). With the correct EXCLUSIVE window,
    z is huge.
    """
    n = 30
    spots = [100.0] * n
    perps: list[float] = []
    for i in range(n - 1):
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))
    # Huge spike at the current bar.
    perps.append(100.0 * 1.01)  # +1% basis vs ±0.01% baseline
    z = compute_basis_zscore(perps, spots, t=29, window=20)
    assert z is not None
    # |1% / ~0.01%| ≈ 100; comfortably > 20.
    assert z > 20.0


@pytest.mark.unit
def test_zscore_negative_when_basis_below_rolling_mean() -> None:
    """Negative deviation → negative z."""
    n = 30
    spots = [100.0] * n
    perps: list[float] = []
    for i in range(n - 1):
        sign = 1.0 if i % 2 == 0 else -1.0
        # Baseline basis around +0.0005 (perp above spot).
        perps.append(100.0 * (1.0 + 0.0005 + 0.00005 * sign))
    # Current bar: perp DROPS to negative basis.
    perps.append(100.0 * (1.0 - 0.005))  # -50bp basis vs +5bp baseline
    z = compute_basis_zscore(perps, spots, t=29, window=20)
    assert z is not None
    assert z < -5.0


# ---------------------------------------------------------------------------
# Simulator — input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_empty_input_returns_empty() -> None:
    """No bars in, no trades out, equity unchanged."""
    trades, equity, curve = simulate_perp_spot_basis(
        perp_closes=[],
        spot_closes=[],
        candle_close_times_ms=[],
        params=_small_params(),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert curve == []


@pytest.mark.unit
def test_simulate_length_mismatch_raises() -> None:
    """spot_closes / perp_closes length mismatch must fail fast."""
    with pytest.raises(ValueError, match="spot_closes length"):
        simulate_perp_spot_basis(
            perp_closes=[100.0, 100.5, 101.0],
            spot_closes=[100.0, 100.5],
            candle_close_times_ms=_times(3),
            params=_small_params(),
        )


@pytest.mark.unit
def test_simulate_candle_times_length_mismatch_raises() -> None:
    """candle_close_times_ms length mismatch must fail fast."""
    with pytest.raises(ValueError, match="candle_close_times_ms"):
        simulate_perp_spot_basis(
            perp_closes=[100.0, 100.5],
            spot_closes=[100.0, 100.5],
            candle_close_times_ms=_times(5),
            params=_small_params(),
        )


@pytest.mark.unit
def test_simulate_regime_contract_partial_raises() -> None:
    """regime_filter + regime_history must travel together."""
    perps, spots = _noisy_basis_series(n=30)
    with pytest.raises(ValueError, match="regime"):
        simulate_perp_spot_basis(
            perp_closes=perps,
            spot_closes=spots,
            candle_close_times_ms=_times(30),
            params=_small_params(),
            regime_filter=frozenset({"breakout"}),
            regime_history=None,
        )


@pytest.mark.unit
def test_simulate_regime_history_length_mismatch_raises() -> None:
    """regime_history must align bar-for-bar with closes when in use."""
    perps, spots = _noisy_basis_series(n=30)
    with pytest.raises(ValueError, match="regime_history"):
        simulate_perp_spot_basis(
            perp_closes=perps,
            spot_closes=spots,
            candle_close_times_ms=_times(30),
            params=_small_params(),
            regime_filter=frozenset({"breakout"}),
            regime_history=["breakout"] * 10,  # too short
        )


@pytest.mark.unit
def test_simulate_no_trades_when_warmup_insufficient() -> None:
    """If n_bars <= rolling_window_bars, no signal can fire."""
    n = 15
    perps, spots = _noisy_basis_series(n=n)
    trades, equity, curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert len(curve) == n


# ---------------------------------------------------------------------------
# Simulator — entry / signal direction
# ---------------------------------------------------------------------------


def _series_with_spike_then_revert(
    *,
    n: int = 60,
    spike_idx: int = 25,
    spike_pct: float = 0.01,
    revert_bars: int = 10,
) -> tuple[list[float], list[float]]:
    """Build perp+spot with: quiet basis [0..spike_idx), spike at spike_idx,
    then linear basis revert to near-zero over the next ``revert_bars``.

    Used by the entry / mean-reversion exit tests.
    """
    spots = [100.0] * n
    perps: list[float] = []
    for i in range(spike_idx):
        # Tiny quiet noise so the rolling std > 0.
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))
    # Spike up.
    perps.append(100.0 * (1.0 + spike_pct))
    # Linear revert over `revert_bars`, decaying basis toward 0.
    for j in range(1, n - spike_idx):
        frac = max(0.0, 1.0 - j / max(1, revert_bars))
        perps.append(100.0 * (1.0 + spike_pct * frac))
    return perps, spots


@pytest.mark.unit
def test_simulate_opens_long_spot_short_perp_on_z_spike() -> None:
    """A clean z > +2 spike opens a long_spot_short_perp trade at spike_idx."""
    n = 60
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=20,
    )
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20, time_stop_bars=40),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.side == "long_spot_short_perp"
    assert first.entry_idx == spike_idx
    assert first.entry_z > 2.0
    # Notional matched at entry to within penny precision.
    spot_notional = first.entry_spot_price * first.spot_qty
    perp_notional = first.entry_perp_price * first.perp_qty
    assert spot_notional == pytest.approx(perp_notional, rel=1e-9)


@pytest.mark.unit
def test_simulate_no_entry_when_z_below_threshold() -> None:
    """Quiet basis everywhere → no z > +2 firing → no trades."""
    n = 60
    perps, spots = _noisy_basis_series(n=n, basis_noise=0.0001)
    trades, equity, curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert curve[0] == pytest.approx(100_000.0)
    assert curve[-1] == pytest.approx(100_000.0)


# ---------------------------------------------------------------------------
# Simulator — exit reasons (mean_reversion, time_stop, per_leg_stop, EOS)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_exit_mean_reversion() -> None:
    """Spike + quick revert → mean_reversion exit, both legs profitable."""
    n = 60
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=8,
    )
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            time_stop_bars=50,
            exit_z=0.5,
            per_leg_stop_pct=0.10,  # very wide, won't trigger
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "mean_reversion"
    # On a spot-flat / perp-spike pattern with quick revert: short-perp
    # captures the convergence; gross_pnl should be > 0.
    assert first.gross_pnl > 0.0


@pytest.mark.unit
def test_simulate_exit_time_stop() -> None:
    """Spike with z staying > exit_z for a long time → time_stop exit."""
    n = 80
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=200,
    )
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            time_stop_bars=15,
            exit_z=-5.0,  # never trigger mean-reversion
            per_leg_stop_pct=0.50,  # never trigger
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "time_stop"
    assert first.exit_idx == first.entry_idx + 15


@pytest.mark.unit
def test_simulate_exit_per_leg_stop_on_spot_drop() -> None:
    """Long-spot leg drops 3% from entry → per_leg_stop exit."""
    n = 60
    spike_idx = 25
    spots = [100.0] * n
    perps: list[float] = []
    for i in range(spike_idx):
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))
    # Spike.
    perps.append(100.0 * 1.01)
    # Spot CRASHES 5% on the bar after entry.
    spots[spike_idx + 1] = 100.0 * 0.95
    # Continue with quiet basis.
    for j in range(1, n - spike_idx):
        perps.append(100.0)
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            per_leg_stop_pct=0.03,
            time_stop_bars=200,
            exit_z=-10.0,
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "per_leg_stop"
    # Spot exit must be at the stop level (3% below entry).
    expected_stop = first.entry_spot_price * 0.97
    assert first.exit_spot_price == pytest.approx(expected_stop, rel=1e-9)


@pytest.mark.unit
def test_simulate_exit_per_leg_stop_on_perp_spike() -> None:
    """Short-perp leg rises 3% from entry → per_leg_stop exit."""
    n = 60
    spike_idx = 25
    spots = [100.0] * n
    perps: list[float] = []
    for i in range(spike_idx):
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))
    # Initial spike.
    entry_perp = 100.0 * 1.01
    perps.append(entry_perp)
    # Next bar: perp RUNS another 5%.
    perps.append(entry_perp * 1.05)
    for j in range(2, n - spike_idx):
        perps.append(entry_perp)
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            per_leg_stop_pct=0.03,
            time_stop_bars=200,
            exit_z=-10.0,
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "per_leg_stop"
    # Perp exit must be at the stop level (3% above entry).
    expected_stop = first.entry_perp_price * 1.03
    assert first.exit_perp_price == pytest.approx(expected_stop, rel=1e-9)


@pytest.mark.unit
def test_simulate_pessimistic_per_leg_stop_wins_over_mean_revert() -> None:
    """If a per-leg stop AND mean-reversion both fire on the same bar,
    the per-leg stop wins (pessimistic)."""
    n = 60
    spike_idx = 25
    spots = [100.0] * n
    perps: list[float] = []
    for i in range(spike_idx):
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))
    # Entry spike.
    perps.append(100.0 * 1.01)
    # Next bar: perp DROPS so z would mean-revert (negative basis), AND
    # spot crashes 5% triggering the per-leg stop.
    perps.append(100.0 * 0.99)
    spots[spike_idx + 1] = 100.0 * 0.95
    for j in range(2, n - spike_idx):
        perps.append(100.0)
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            per_leg_stop_pct=0.03,
            time_stop_bars=200,
            exit_z=0.5,
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.exit_reason == "per_leg_stop"


@pytest.mark.unit
def test_simulate_end_of_series_force_close() -> None:
    """Position open at last bar → end_of_series exit."""
    n = 30
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=200,
    )
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            time_stop_bars=200,
            exit_z=-5.0,
            per_leg_stop_pct=0.50,
        ),
    )
    if trades:
        last = trades[-1]
        assert last.exit_reason == "end_of_series"
        assert last.exit_idx == n - 1


# ---------------------------------------------------------------------------
# Simulator — cooldown
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_cooldown_blocks_immediate_re_entry() -> None:
    """After a trade closes, the next signal within cooldown_bars is ignored."""
    n = 100
    spots = [100.0] * n
    # Quiet baseline.
    perps: list[float] = []
    for i in range(25):
        sign = 1.0 if i % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))
    # Spike at 25.
    perps.append(100.0 * 1.01)
    # Quick mean-revert by bar 27.
    perps.append(100.0)
    perps.append(100.0)
    # Re-spike at bar 28 (within cooldown_bars=5 of close at 27).
    perps.append(100.0 * 1.01)
    perps.append(100.0)
    # Fill the rest quiet.
    while len(perps) < n:
        sign = 1.0 if len(perps) % 2 == 0 else -1.0
        perps.append(100.0 * (1.0 + 0.0001 * sign))

    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            cooldown_bars=10,
            per_leg_stop_pct=0.50,
            time_stop_bars=20,
            exit_z=0.5,
        ),
    )
    # Two spikes in the data, but only one trade should fire because the
    # second one falls inside the cooldown window after the first closes.
    # (May still get a 2nd trade later, but the immediate re-entry must
    # be blocked.)
    if len(trades) >= 2:
        # If a second trade exists, it must be AFTER cooldown.
        gap = trades[1].entry_idx - trades[0].exit_idx
        assert gap >= 10, f"second trade fired {gap} bars after first closed; cooldown=10"


@pytest.mark.unit
def test_simulate_does_not_pyramid_concurrent_signals() -> None:
    """While a position is open, a second signal must not stack another."""
    n = 60
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.02,
        revert_bars=200,
    )
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(
            rolling_window_bars=20,
            time_stop_bars=100,
            per_leg_stop_pct=0.50,
            exit_z=-5.0,
        ),
    )
    # While the position is open from bar 25 onwards, no second trade
    # may have been opened.
    for i in range(len(trades) - 1):
        assert trades[i].exit_idx <= trades[i + 1].entry_idx


# ---------------------------------------------------------------------------
# Simulator — regime filter
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_regime_filter_blocks_entry() -> None:
    """When the regime filter excludes every bar, no trades fire."""
    n = 60
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=10,
    )
    regime_history = ["ranging"] * n
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20),
        regime_filter=frozenset({"breakout"}),
        regime_history=regime_history,
    )
    assert trades == []


@pytest.mark.unit
def test_simulate_regime_filter_admits_entry() -> None:
    """When the regime filter permits the entry bar, trade opens as normal."""
    n = 60
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=10,
    )
    regime_history = ["breakout"] * n
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
        regime_filter=frozenset({"breakout"}),
        regime_history=regime_history,
    )
    assert len(trades) >= 1
    assert trades[0].entry_idx == spike_idx


# ---------------------------------------------------------------------------
# Simulator — accounting invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_equity_curve_length_matches_closes() -> None:
    """Equity curve must have one point per bar (alignment guarantee)."""
    n = 60
    perps, spots = _noisy_basis_series(n=n)
    trades, _equity, curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20),
    )
    assert len(curve) == n


@pytest.mark.unit
def test_simulate_accounting_identity_holds() -> None:
    """final_equity ≈ initial_capital + sum(total_pnl)."""
    n = 80
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=8,
    )
    trades, equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20, time_stop_bars=20),
        slippage_bps=5.0,
        fee_rate_bps=10.0,
    )
    expected = 100_000.0 + sum(t.total_pnl for t in trades)
    assert equity == pytest.approx(expected, rel=1e-9, abs=1e-6)


@pytest.mark.unit
def test_simulate_costs_reduce_pnl() -> None:
    """Higher slippage + fees strictly decrease per-trade total_pnl."""
    n = 80
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=8,
    )
    params = _small_params(rolling_window_bars=20, time_stop_bars=20)

    cheap, _e1, _c1 = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive, _e2, _c2 = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=params,
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    assert len(cheap) == len(expensive)
    for c, e in zip(cheap, expensive, strict=True):
        assert c.gross_pnl == pytest.approx(e.gross_pnl, rel=1e-9)
        assert e.total_pnl < c.total_pnl


@pytest.mark.unit
def test_simulate_trade_fields_consistent() -> None:
    """Trade object invariants on a non-degenerate run."""
    n = 80
    spike_idx = 25
    perps, spots = _series_with_spike_then_revert(
        n=n,
        spike_idx=spike_idx,
        spike_pct=0.01,
        revert_bars=8,
    )
    trades, _equity, _curve = simulate_perp_spot_basis(
        perp_closes=perps,
        spot_closes=spots,
        candle_close_times_ms=_times(n),
        params=_small_params(rolling_window_bars=20, time_stop_bars=20),
    )
    for t in trades:
        assert isinstance(t, PerpSpotBasisTrade)
        assert t.side == "long_spot_short_perp"
        assert t.exit_idx > t.entry_idx
        assert t.entry_spot_price > 0
        assert t.entry_perp_price > 0
        assert t.spot_qty > 0
        assert t.perp_qty > 0
        # Gross = spot_pnl + perp_pnl exactly.
        assert t.gross_pnl == pytest.approx(t.spot_pnl + t.perp_pnl, rel=1e-9)
        assert t.exit_reason in (
            "mean_reversion",
            "time_stop",
            "per_leg_stop",
            "end_of_series",
        )
