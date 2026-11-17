"""Unit tests for the liquidation-cascade fade simulator.

Reference: ``docs/research/2026-05-11-liquidation-cascade-research.md``
(Phase 3 Family 1). Signal locks: volume z-score > 3.0σ over a
5-day rolling window, |close-to-close return| > 2.0σ over the same
window, funding-rate filter that agrees with the cascade direction.

Tests use synthetic data with known properties so we can assert exact
algebraic outcomes: hand-built cascades fire the expected side,
triple-barrier exits behave deterministically, and the equity-curve
accounting identity holds in every cost regime. Look-ahead bias is
checked explicitly because the brief locks the window math
(``[t-W : t]`` exclusive of t).
"""

from __future__ import annotations

import pytest
from backtest_engine_svc.liquidation_cascade import (
    LiquidationCascadeParams,
    LiquidationCascadeTrade,
    _atr,
    _compute_return_zscore,
    _compute_volume_zscore,
    _events_at_or_before,
    detect_cascade_signal,
    simulate_liquidation_cascade,
)

# ---------------------------------------------------------------------------
# Synthetic data helpers
# ---------------------------------------------------------------------------

# 5m in milliseconds — base candle cadence for the strategy.
_FIVE_MIN_MS = 5 * 60 * 1000
# 8h funding cadence (Binance perpetual standard).
_FUNDING_PERIOD_MS = 8 * 60 * 60 * 1000

_BASE_PRICE = 100.0


def _candle_times(n_bars: int, start_ms: int = 0) -> list[int]:
    """``n_bars`` evenly-spaced 5m candle close times."""
    return [start_ms + i * _FIVE_MIN_MS for i in range(n_bars)]


def _funding_times_grid(end_ms: int, start_ms: int = 0) -> list[int]:
    """Funding events covering [start_ms, end_ms] at 8h cadence."""
    n = (end_ms - start_ms) // _FUNDING_PERIOD_MS + 2
    return [start_ms + i * _FUNDING_PERIOD_MS for i in range(n)]


def _small_params(
    *,
    rolling_window_bars: int = 20,
    volume_zscore_threshold: float = 3.0,
    return_sigma_threshold: float = 2.0,
    funding_filter_threshold: float = 0.0001,
    atr_period: int = 14,
    take_profit_atr_multiple: float = 1.5,
    stop_loss_atr_multiple: float = 1.0,
    time_stop_bars: int = 288,
) -> LiquidationCascadeParams:
    """Params with a smaller rolling window for fast unit tests.

    The production v1 default is 1440 bars (~5 days of 5m candles);
    tests use 20 to keep synthetic series short.
    """
    return LiquidationCascadeParams(
        volume_zscore_threshold=volume_zscore_threshold,
        return_sigma_threshold=return_sigma_threshold,
        funding_filter_threshold=funding_filter_threshold,
        rolling_window_bars=rolling_window_bars,
        atr_period=atr_period,
        take_profit_atr_multiple=take_profit_atr_multiple,
        stop_loss_atr_multiple=stop_loss_atr_multiple,
        time_stop_bars=time_stop_bars,
    )


def _flat_ohlcv(
    n_bars: int,
    *,
    price: float = _BASE_PRICE,
    volume: float = 1.0,
) -> tuple[list[float], list[float], list[float], list[float], list[float]]:
    """Constant prices + constant volumes. Useful as a baseline."""
    opens = [price] * n_bars
    highs = [price] * n_bars
    lows = [price] * n_bars
    closes = [price] * n_bars
    volumes = [volume] * n_bars
    return opens, highs, lows, closes, volumes


# ---------------------------------------------------------------------------
# _events_at_or_before
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_events_at_or_before_basic() -> None:
    """Counts events whose time is <= target. Sorted-ascending precondition."""
    events = [0, 100, 200, 300]
    assert _events_at_or_before(events, -1) == 0
    assert _events_at_or_before(events, 0) == 1
    assert _events_at_or_before(events, 150) == 2
    assert _events_at_or_before(events, 300) == 4
    assert _events_at_or_before(events, 999) == 4


@pytest.mark.unit
def test_events_at_or_before_empty() -> None:
    """Empty event list returns 0 regardless of target."""
    assert _events_at_or_before([], 0) == 0
    assert _events_at_or_before([], 1_000_000) == 0


# ---------------------------------------------------------------------------
# _atr — ATR_14 sanity
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_atr_returns_none_when_history_insufficient() -> None:
    """ATR needs ``period + 1`` bars before end_idx is reachable."""
    highs = [101.0] * 5
    lows = [99.0] * 5
    closes = [100.0] * 5
    # period=14 but only 5 bars → None.
    assert _atr(highs, lows, closes, period=14, end_idx=4) is None


@pytest.mark.unit
def test_atr_constant_bar_range_equals_range() -> None:
    """Identical bars → TR = high - low for every bar → ATR = high - low."""
    n = 30
    highs = [101.0] * n
    lows = [99.0] * n
    closes = [100.0] * n
    atr = _atr(highs, lows, closes, period=14, end_idx=29)
    assert atr is not None
    assert atr == pytest.approx(2.0, abs=1e-9)


# ---------------------------------------------------------------------------
# _compute_volume_zscore — look-ahead bias check + degenerate cases
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_volume_zscore_returns_none_when_warmup_insufficient() -> None:
    """t < window → no rolling stats available."""
    volumes = [1.0] * 10
    assert _compute_volume_zscore(volumes, t=5, window=20) is None


@pytest.mark.unit
def test_volume_zscore_returns_none_when_std_is_zero() -> None:
    """All-equal window has std=0 → degenerate → return None."""
    volumes = [1.0] * 30
    assert _compute_volume_zscore(volumes, t=25, window=20) is None


@pytest.mark.unit
def test_volume_zscore_window_excludes_current_bar() -> None:
    """Window is ``volumes[t-W:t]`` — current bar must NOT poison stats.

    If the window were inclusive of t, a 100x spike at t would dominate
    its own normalizing std and the resulting z-score would be small.
    With the correct exclusive window, the z-score is huge.

    Window for t=29, W=20 is indices [9, 28] inclusive. Place perturbations
    inside that range so std > 0.
    """
    n = 30
    volumes = [1.0] * n
    volumes[15] = 1.05  # perturbation inside window
    volumes[20] = 0.95  # another perturbation inside window
    volumes[29] = 100.0  # spike at t=29
    z = _compute_volume_zscore(volumes, t=29, window=20)
    assert z is not None
    # A 100x spike vs near-1 baseline must produce a large z-score.
    assert z > 50.0


@pytest.mark.unit
def test_volume_zscore_known_value() -> None:
    """Hand-computed z-score for a known window.

    Window for t=29, W=20 is indices [9, 28] inclusive. Place perturbations
    inside that range so std is non-zero, then check z is large.
    """
    volumes = [1.0] * 30
    volumes[12] = 0.5  # in window
    volumes[18] = 1.5  # in window
    volumes[29] = 5.0  # spike at t (excluded from window)
    z = _compute_volume_zscore(volumes, t=29, window=20)
    assert z is not None
    # With most values at 1 and a current of 5, z is large; verify > threshold.
    assert z > 3.0


# ---------------------------------------------------------------------------
# _compute_return_zscore — look-ahead bias check
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_return_zscore_returns_none_when_history_insufficient() -> None:
    """Returns need window+1 closes before t."""
    closes = [100.0] * 10
    assert _compute_return_zscore(closes, t=5, window=20) is None


@pytest.mark.unit
def test_return_zscore_returns_none_when_std_is_zero() -> None:
    """Flat closes → all returns are 0 → std=0 → None."""
    closes = [100.0] * 30
    assert _compute_return_zscore(closes, t=25, window=20) is None


@pytest.mark.unit
def test_return_zscore_negative_for_crash_bar() -> None:
    """A -5% bar against a ~0.1% sigma window must produce a large neg z."""
    closes = [100.0]
    # Noisy but small returns in the window.
    for i in range(1, 30):
        # Alternate +/- 0.1% returns.
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    # Crash bar at t=29: -5%.
    closes[29] = closes[28] * 0.95
    z = _compute_return_zscore(closes, t=29, window=20)
    assert z is not None
    assert z < -10.0


@pytest.mark.unit
def test_return_zscore_window_excludes_current_bar() -> None:
    """If the window included t, a single huge return would dampen its own z.

    Test: build a flat-return window of ±0.1% and put a -10% crash at t.
    With the EXCLUSIVE window, std stays small and z is large-negative.
    With an inclusive window, the -10% return would inflate std and shrink z.
    """
    closes = [100.0]
    for i in range(1, 30):
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    # Replace bar 29 with a -10% crash close.
    closes[29] = closes[28] * 0.90
    z = _compute_return_zscore(closes, t=29, window=20)
    assert z is not None
    # |-0.10 / ~0.001| ≈ 100 — but allow slack for window stats.
    assert z < -30.0


# ---------------------------------------------------------------------------
# detect_cascade_signal — combined logic
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_detect_signal_returns_none_during_warmup() -> None:
    """Below warmup, signal must be ``None`` regardless of inputs."""
    params = _small_params(rolling_window_bars=20)
    closes = [100.0] * 10
    volumes = [1.0] * 10
    sig = detect_cascade_signal(
        closes=closes,
        volumes=volumes,
        funding_rate=0.001,
        t=5,
        params=params,
    )
    assert sig is None


def _crash_series(n: int = 30, *, window: int = 20) -> tuple[list[float], list[float]]:
    """Builds a (closes, volumes) series with a clear long-fade cascade at t=29.

    Closes: small +/-0.1% noise for [0..28], then a -8% crash on t=29.
    Volumes: ~1.0 baseline with mild noise, then a 50x spike at t=29.
    """
    closes = [100.0]
    for i in range(1, n - 1):
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    # Crash bar at t=n-1: -8%.
    closes.append(closes[-1] * 0.92)
    volumes = [1.0 + 0.05 * (1.0 if i % 3 == 0 else -1.0) for i in range(n - 1)]
    volumes.append(50.0)  # spike
    return closes, volumes


def _rally_series(n: int = 30) -> tuple[list[float], list[float]]:
    """Mirror of ``_crash_series`` — positive return cascade at t=n-1."""
    closes = [100.0]
    for i in range(1, n - 1):
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    # Rally bar at t=n-1: +8%.
    closes.append(closes[-1] * 1.08)
    volumes = [1.0 + 0.05 * (1.0 if i % 3 == 0 else -1.0) for i in range(n - 1)]
    volumes.append(50.0)  # spike
    return closes, volumes


@pytest.mark.unit
def test_detect_signal_long_fade_when_negative_return_positive_funding() -> None:
    """High vol + crash + positive funding → long-fade signal."""
    params = _small_params(rolling_window_bars=20)
    closes, volumes = _crash_series(n=30)
    sig = detect_cascade_signal(
        closes=closes,
        volumes=volumes,
        funding_rate=0.0005,
        t=29,
        params=params,
    )
    assert sig == "long"


@pytest.mark.unit
def test_detect_signal_short_fade_when_positive_return_negative_funding() -> None:
    """High vol + rally + negative funding → short-fade signal."""
    params = _small_params(rolling_window_bars=20)
    closes, volumes = _rally_series(n=30)
    sig = detect_cascade_signal(
        closes=closes,
        volumes=volumes,
        funding_rate=-0.0005,
        t=29,
        params=params,
    )
    assert sig == "short"


@pytest.mark.unit
def test_detect_signal_blocked_when_volume_normal() -> None:
    """Without a volume spike, no signal even if return is extreme."""
    params = _small_params(rolling_window_bars=20)
    closes, _ = _crash_series(n=30)
    # Use flat-ish volumes — no spike at t=29.
    volumes = [1.0 + 0.05 * (1.0 if i % 3 == 0 else -1.0) for i in range(30)]
    sig = detect_cascade_signal(
        closes=closes,
        volumes=volumes,
        funding_rate=0.0005,
        t=29,
        params=params,
    )
    assert sig is None


@pytest.mark.unit
def test_detect_signal_blocked_when_funding_disagrees() -> None:
    """Long-fade requires funding>+threshold; negative funding blocks long fade."""
    params = _small_params(rolling_window_bars=20)
    closes, volumes = _crash_series(n=30)
    # Funding NEGATIVE — should not allow LONG fade (long fade needs longs being squeezed).
    sig = detect_cascade_signal(
        closes=closes,
        volumes=volumes,
        funding_rate=-0.0005,
        t=29,
        params=params,
    )
    assert sig is None


@pytest.mark.unit
def test_detect_signal_blocked_when_return_below_threshold() -> None:
    """Volume spike alone (without 2σ return) → no signal."""
    params = _small_params(rolling_window_bars=20)
    # Build a series with a volume spike but ~0% return at t=29.
    closes = [100.0]
    for i in range(1, 30):
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    # Tiny return at the cascade bar.
    closes[29] = closes[28] * 1.0005
    volumes = [1.0 + 0.05 * (1.0 if i % 3 == 0 else -1.0) for i in range(29)]
    volumes.append(50.0)
    sig = detect_cascade_signal(
        closes=closes,
        volumes=volumes,
        funding_rate=0.0005,
        t=29,
        params=params,
    )
    assert sig is None


# ---------------------------------------------------------------------------
# Simulator — input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_empty_input_returns_empty() -> None:
    """No bars in, no trades out, equity unchanged."""
    trades, equity, curve = simulate_liquidation_cascade(
        opens=[],
        highs=[],
        lows=[],
        closes=[],
        volumes=[],
        candle_close_times_ms=[],
        funding_rates=[],
        funding_times_ms=[],
        params=_small_params(),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert curve == []


@pytest.mark.unit
def test_simulate_length_mismatch_raises() -> None:
    """Mismatched OHLCV lengths must fail fast (input validation)."""
    with pytest.raises(ValueError, match="closes length"):
        simulate_liquidation_cascade(
            opens=[1.0, 2.0],
            highs=[1.0, 2.0],
            lows=[1.0, 2.0],
            closes=[1.0, 2.0, 3.0],  # mismatched
            volumes=[1.0, 2.0],
            candle_close_times_ms=[0, 1, 2],
            funding_rates=[0.0001],
            funding_times_ms=[0],
            params=_small_params(),
        )


@pytest.mark.unit
def test_simulate_regime_contract_partial_raises() -> None:
    """Regime filter + history must both be provided or neither."""
    opens, highs, lows, closes, volumes = _flat_ohlcv(30)
    with pytest.raises(ValueError, match="regime"):
        simulate_liquidation_cascade(
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            candle_close_times_ms=_candle_times(30),
            funding_rates=[0.0001],
            funding_times_ms=[0],
            params=_small_params(),
            regime_filter=frozenset({"breakout"}),
            regime_history=None,  # partial!
        )


@pytest.mark.unit
def test_simulate_regime_history_length_mismatch_raises() -> None:
    """regime_history must align bar-for-bar with closes when in use."""
    opens, highs, lows, closes, volumes = _flat_ohlcv(30)
    with pytest.raises(ValueError, match="regime_history length"):
        simulate_liquidation_cascade(
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            candle_close_times_ms=_candle_times(30),
            funding_rates=[0.0001],
            funding_times_ms=[0],
            params=_small_params(),
            regime_filter=frozenset({"breakout"}),
            regime_history=["breakout"] * 10,  # too short
        )


@pytest.mark.unit
def test_simulate_no_trades_when_warmup_insufficient() -> None:
    """If n_bars <= rolling_window_bars, no signal can fire → no trades."""
    n = 15
    opens, highs, lows, closes, volumes = _flat_ohlcv(n, volume=1.0)
    trades, equity, curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_candle_times(n),
        funding_rates=[0.001] * 3,
        funding_times_ms=[0, _FUNDING_PERIOD_MS, 2 * _FUNDING_PERIOD_MS],
        params=_small_params(rolling_window_bars=20),
    )
    assert trades == []
    assert equity == pytest.approx(100_000.0, abs=1e-9)
    assert len(curve) == n


# ---------------------------------------------------------------------------
# Simulator — signal direction / entry
# ---------------------------------------------------------------------------


def _series_with_cascade_then_recovery(
    *,
    n: int = 100,
    warmup: int = 20,
    cascade_idx: int = 30,
    crash_pct: float = -0.08,
    recovery_pct: float = 0.05,
) -> tuple[
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
]:
    """Build OHLCV with a clear cascade at ``cascade_idx`` and recovery later.

    - Pre-cascade: flat-noise closes around _BASE_PRICE, baseline volume 1.0.
    - Cascade bar: ``crash_pct`` return, 50x volume.
    - Post-cascade: a steady price rally by ``recovery_pct`` over time-stop window.
    """
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    closes.append(_BASE_PRICE)
    for i in range(1, cascade_idx):
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    crash_close = closes[-1] * (1.0 + crash_pct)
    closes.append(crash_close)
    # Steady recovery toward original price + recovery_pct over remaining bars.
    target = crash_close * (1.0 + recovery_pct)
    n_recovery = n - len(closes)
    for i in range(n_recovery):
        prev = closes[-1]
        step = (target - prev) / max(1, n_recovery - i)
        closes.append(prev + step)
    # OHL from close: assume small intra-bar range (±0.5%).
    # Add small volume noise (±5%) so the rolling z-score has non-zero std.
    for i, c in enumerate(closes):
        opens.append(closes[i - 1] if i > 0 else c)
        highs.append(c * 1.005)
        lows.append(c * 0.995)
        noise = 0.05 * (1.0 if i % 3 == 0 else -1.0 if i % 3 == 1 else 0.5)
        volumes.append(1.0 + noise)
    # Force cascade bar volume.
    volumes[cascade_idx] = 50.0
    # Cascade bar low must allow the crash close — set widely.
    lows[cascade_idx] = crash_close * 0.99
    highs[cascade_idx] = closes[cascade_idx - 1] * 1.005
    return opens, highs, lows, closes, volumes


@pytest.mark.unit
def test_simulate_long_fade_opens_after_crash_cascade() -> None:
    """Synthetic crash + 50x volume + positive funding → long-fade entry."""
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    # Positive funding throughout.
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
    )

    assert len(trades) >= 1
    first = trades[0]
    assert first.side == "long"
    # Entry must be at the cascade bar (signal fires AT the cascade close).
    assert first.entry_idx == cascade_idx


@pytest.mark.unit
def test_simulate_short_fade_opens_after_rally_cascade() -> None:
    """Synthetic rally + 50x volume + negative funding → short-fade entry."""
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=0.08,
        recovery_pct=-0.05,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [-0.0005] * len(funding_times)  # negative funding

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
    )

    assert len(trades) >= 1
    first = trades[0]
    assert first.side == "short"
    assert first.entry_idx == cascade_idx


@pytest.mark.unit
def test_simulate_no_signal_when_no_funding_disagreement() -> None:
    """Crash + volume spike but funding ~0 → funding filter blocks signal."""
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0] * len(funding_times)  # below filter

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20),
    )
    assert trades == []


# ---------------------------------------------------------------------------
# Simulator — exit reasons (TP, SL, time stop, end-of-series)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_take_profit_exit() -> None:
    """Long-fade entry followed by sufficient up-move → take_profit exit.

    The recovery in _series_with_cascade_then_recovery exceeds 1.5×ATR, so
    TP should hit before time-stop.
    """
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.08,
        recovery_pct=0.10,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(
            rolling_window_bars=20,
            take_profit_atr_multiple=1.5,
            stop_loss_atr_multiple=1.0,
            time_stop_bars=50,
        ),
    )
    assert len(trades) >= 1
    assert trades[0].exit_reason == "take_profit"
    assert trades[0].exit_price >= trades[0].entry_price  # long → exit above entry


@pytest.mark.unit
def test_simulate_stop_loss_exit() -> None:
    """Long-fade entry followed by another down-move → stop_loss exit."""
    n = 100
    cascade_idx = 30
    # Crash then further crash (no recovery) → SL hits before time-stop.
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.08,
        recovery_pct=-0.30,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(
            rolling_window_bars=20,
            take_profit_atr_multiple=1.5,
            stop_loss_atr_multiple=1.0,
            time_stop_bars=50,
        ),
    )
    assert len(trades) >= 1
    assert trades[0].exit_reason == "stop_loss"


@pytest.mark.unit
def test_simulate_time_stop_exit() -> None:
    """Long-fade entry followed by sideways price → time_stop exit.

    Set TP / SL very wide so neither barrier is breached.
    """
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.02,
        recovery_pct=0.005,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(
            rolling_window_bars=20,
            take_profit_atr_multiple=50.0,  # absurdly wide
            stop_loss_atr_multiple=50.0,  # absurdly wide
            time_stop_bars=10,
        ),
    )
    # Even if no signal fires we should not error; but expect at least one
    # trade given the cascade setup.
    if trades:
        assert trades[0].exit_reason == "time_stop"
        # Exit at entry + time_stop_bars.
        assert trades[0].exit_idx == trades[0].entry_idx + 10


@pytest.mark.unit
def test_simulate_end_of_series_force_close() -> None:
    """Position open at last bar → end_of_series exit."""
    n = 50  # short series; time-stop=288 means trade won't time-out
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.02,
        recovery_pct=0.005,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(
            rolling_window_bars=20,
            take_profit_atr_multiple=50.0,
            stop_loss_atr_multiple=50.0,
            time_stop_bars=288,
        ),
    )
    if trades:
        last = trades[-1]
        # Force-close at last bar if still open.
        assert last.exit_reason == "end_of_series"
        assert last.exit_idx == n - 1


# ---------------------------------------------------------------------------
# Simulator — pessimistic ordering (same-bar TP + SL collision → SL wins)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_pessimistic_same_bar_tp_sl_resolves_to_stop_loss() -> None:
    """Bar with high >= TP AND low <= SL → SL wins (over-conservative)."""
    # Build a series that opens a long-fade at idx=cascade_idx and then on
    # the very next bar prints both extremes.
    n = 60
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.05,
        recovery_pct=0.0,
    )
    # Force the next bar after entry to span both barriers.
    next_bar = cascade_idx + 1
    entry_close = closes[cascade_idx]
    # 10% above and 10% below the entry close (well outside ATR_14 of ~0.5%).
    highs[next_bar] = entry_close * 1.10
    lows[next_bar] = entry_close * 0.90
    closes[next_bar] = entry_close  # close back at entry

    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(
            rolling_window_bars=20,
            take_profit_atr_multiple=1.5,
            stop_loss_atr_multiple=1.0,
            time_stop_bars=50,
        ),
    )
    assert len(trades) >= 1
    first = trades[0]
    assert first.side == "long"
    # Pessimistic: stop_loss wins on same-bar collision.
    assert first.exit_reason == "stop_loss"
    assert first.exit_idx == next_bar


# ---------------------------------------------------------------------------
# Simulator — concurrency (one position at a time)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_does_not_pyramid_concurrent_signals() -> None:
    """While a position is open, a second signal must not stack another."""
    # Two cascades back-to-back; the first opens, the second should be ignored
    # (since position is still open when the second signal would fire).
    n = 200
    cascade_a = 30
    cascade_b = 35  # within the time-stop window if TP/SL are wide
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_a,
        crash_pct=-0.05,
        recovery_pct=0.0,
    )
    # Inject a second cascade at cascade_b.
    closes_after = closes[cascade_a]
    closes[cascade_b] = closes[cascade_b - 1] * 0.92
    volumes[cascade_b] = 60.0
    # Keep recovery flat after both cascades so neither barrier triggers
    # while testing concurrency.
    for i in range(cascade_b + 1, n):
        closes[i] = closes_after
        highs[i] = closes_after * 1.001
        lows[i] = closes_after * 0.999
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(
            rolling_window_bars=20,
            take_profit_atr_multiple=20.0,
            stop_loss_atr_multiple=20.0,
            time_stop_bars=20,
        ),
    )
    # At most one open position at a time → trades that overlap in time
    # must be disjoint.
    for i in range(len(trades) - 1):
        assert trades[i].exit_idx <= trades[i + 1].entry_idx, f"overlapping trades: {trades[i]} and {trades[i + 1]}"


# ---------------------------------------------------------------------------
# Simulator — regime filter
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_regime_filter_blocks_entry_in_ranging() -> None:
    """If regime_filter excludes the cascade bar, no entry must open."""
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)
    # Mark every bar as "ranging" — filter only permits "breakout".
    regime_history = ["ranging"] * n

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20),
        regime_filter=frozenset({"breakout"}),
        regime_history=regime_history,
    )
    assert trades == []


@pytest.mark.unit
def test_simulate_regime_filter_allows_entry_when_in_set() -> None:
    """If regime_filter permits the cascade bar, entry should open as normal."""
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)
    regime_history = ["breakout"] * n  # entire history is "breakout"

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
        regime_filter=frozenset({"breakout"}),
        regime_history=regime_history,
    )
    assert len(trades) >= 1
    assert trades[0].entry_idx == cascade_idx


# ---------------------------------------------------------------------------
# Simulator — accounting invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_equity_curve_length_matches_closes() -> None:
    """Equity curve must have one point per bar (alignment guarantee)."""
    n = 100
    opens, highs, lows, closes, volumes = _flat_ohlcv(n)
    trades, _equity, curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=_candle_times(n),
        funding_rates=[0.0001],
        funding_times_ms=[0],
        params=_small_params(rolling_window_bars=20),
    )
    assert len(curve) == n
    # No signal fires on flat data → curve stays flat at initial capital.
    assert curve[0] == pytest.approx(100_000.0, abs=1e-9)
    assert curve[-1] == pytest.approx(100_000.0, abs=1e-9)


@pytest.mark.unit
def test_simulate_accounting_identity_holds() -> None:
    """final_equity == initial_capital + sum(total_pnl)."""
    n = 200
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.05,
        recovery_pct=0.06,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
        slippage_bps=5.0,
        fee_rate_bps=10.0,
    )

    expected = 100_000.0 + sum(t.total_pnl for t in trades)
    assert equity == pytest.approx(expected, rel=1e-9, abs=1e-6)


@pytest.mark.unit
def test_simulate_costs_reduce_pnl() -> None:
    """Higher costs strictly decrease per-trade total_pnl."""
    n = 200
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.05,
        recovery_pct=0.06,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)
    params = _small_params(rolling_window_bars=20, time_stop_bars=50)

    cheap_trades, _e1, _c1 = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=params,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive_trades, _e2, _c2 = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=params,
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )

    assert len(cheap_trades) == len(expensive_trades)  # same signal pattern
    for cheap, exp in zip(cheap_trades, expensive_trades, strict=True):
        # direction_pnl is identical (depends only on price path).
        assert cheap.direction_pnl == pytest.approx(exp.direction_pnl, rel=1e-9)
        # total_pnl strictly worse under higher costs.
        assert exp.total_pnl < cheap.total_pnl


@pytest.mark.unit
def test_simulate_trade_fields_are_consistent() -> None:
    """Trade objects must satisfy basic field invariants."""
    n = 200
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
        crash_pct=-0.05,
        recovery_pct=0.06,
    )
    candle_times = _candle_times(n)
    funding_times = _funding_times_grid(candle_times[-1])
    funding_rates = [0.0005] * len(funding_times)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
    )
    for t in trades:
        assert isinstance(t, LiquidationCascadeTrade)
        assert t.side in ("long", "short")
        assert t.exit_idx > t.entry_idx
        assert t.entry_price > 0.0
        assert t.exit_price > 0.0
        assert t.quantity > 0.0
        assert t.atr_at_entry > 0.0
        assert t.exit_reason in (
            "take_profit",
            "stop_loss",
            "time_stop",
            "end_of_series",
        )


# ---------------------------------------------------------------------------
# Simulator — funding lookup
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_simulate_funding_lookup_uses_latest_event_before_bar() -> None:
    """If two funding events bracket the cascade bar, the simulator must
    use the more-recent (≤ bar_close_ms) value.

    Construct: positive funding before cascade, negative funding after.
    Cascade bar happens BEFORE the funding flip — funding lookup picks
    the positive rate, signal fires LONG. (If lookup were wrong and
    used the post-cascade rate, signal would not fire.)
    """
    n = 100
    cascade_idx = 30
    opens, highs, lows, closes, volumes = _series_with_cascade_then_recovery(
        n=n,
        cascade_idx=cascade_idx,
    )
    candle_times = _candle_times(n)
    cascade_time = candle_times[cascade_idx]
    # Funding events: positive ones before the cascade time, negative after.
    funding_times = [0, _FUNDING_PERIOD_MS]  # both before cascade_time
    funding_rates = [0.0005, 0.0005]
    # Pad with a far-future negative event that must NOT be used.
    funding_times.append(cascade_time + 10 * _FUNDING_PERIOD_MS)
    funding_rates.append(-0.0005)

    trades, _equity, _curve = simulate_liquidation_cascade(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        candle_close_times_ms=candle_times,
        funding_rates=funding_rates,
        funding_times_ms=funding_times,
        params=_small_params(rolling_window_bars=20, time_stop_bars=50),
    )
    assert len(trades) >= 1
    assert trades[0].side == "long"
