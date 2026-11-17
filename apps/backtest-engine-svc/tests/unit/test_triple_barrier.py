"""Unit tests for the triple-barrier exit method.

Reference: López de Prado, *Advances in Financial Machine Learning*
(2018), §3.4 "The Triple-Barrier Method".

These tests cover the three pure functions in
``backtest_engine_svc.triple_barrier``:

- :func:`compute_atr` — rolling ATR with first-bar fallback.
- :func:`arm_barriers` — barrier prices + time-barrier index from
  entry context, both long and short.
- :func:`find_exit` — walk-forward search for the first barrier hit,
  including the conservative "SL wins" tie-break for same-bar PT+SL.
"""

from __future__ import annotations

import pytest
from backtest_engine_svc.triple_barrier import (
    TripleBarrierConfig,
    TripleBarrierExit,
    arm_barriers,
    compute_atr,
    find_exit,
)

# ---------------------------------------------------------------------------
# compute_atr
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_atr_basic() -> None:
    """ATR is the simple mean of TR over the period.

    With a constant 1-unit high-low range and zero gap-to-prev-close,
    every TR is 1.0 and the ATR equals 1.0 for any window.
    """
    highs = [10.0, 11.0, 12.0, 13.0, 14.0]
    lows = [9.0, 10.0, 11.0, 12.0, 13.0]
    closes = [10.0, 11.0, 12.0, 13.0, 14.0]
    # period=2 over the last 2 bars: TR_3 = max(13-12, |13-12|, |12-12|) = 1
    # TR_4 = max(14-13, |14-13|, |13-13|) = 1 → ATR = 1.0
    atr = compute_atr(highs, lows, closes, period=2)
    assert atr == pytest.approx(1.0)


@pytest.mark.unit
def test_atr_returns_none_when_too_few_bars() -> None:
    """ATR requires at least period + 1 bars."""
    highs = [10.0, 11.0]
    lows = [9.0, 10.0]
    closes = [10.0, 11.0]
    assert compute_atr(highs, lows, closes, period=14) is None


@pytest.mark.unit
def test_atr_raises_on_mismatched_lengths() -> None:
    """Defensive guard: callers must pre-align the OHLC series."""
    highs = [10.0, 11.0, 12.0]
    lows = [9.0, 10.0]  # short by 1
    closes = [10.0, 11.0, 12.0]
    with pytest.raises(ValueError, match="same length"):
        compute_atr(highs, lows, closes, period=2)


@pytest.mark.unit
def test_atr_first_bar_uses_hl_range() -> None:
    """The TR formula uses ``|high - prev_close|``; the first bar in
    the *full series* has no previous close and falls back to the
    high-low range.

    With the ``len(highs) >= period + 1`` guard, the rolling window
    never visits index 0 in practice — the fallback exists as a
    defensive branch in case future callers shrink the input. This
    test exercises a window that touches index 1 (the first bar that
    *does* have a previous close) to anchor the formula:
    ``TR_1 = max(high_1 - low_1, |high_1 - close_0|, |low_1 - close_0|)``.
    """
    highs = [10.0, 12.0]
    lows = [8.0, 11.0]
    closes = [9.0, 11.5]
    # period=1 → window is the last 1 bar (i==1):
    #   TR_1 = max(12-11, |12-9|, |11-9|) = 3.0
    atr = compute_atr(highs, lows, closes, period=1)
    assert atr == pytest.approx(3.0)


# ---------------------------------------------------------------------------
# arm_barriers
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_arm_barriers_long() -> None:
    """Long: PT above entry, SL below.

    entry=100, atr=2 (atr_pct=0.02), pt_mult=2 → PT=100*1.04=104
    sl_mult=1.5 → SL=100*(1 - 0.03)=97
    """
    cfg = TripleBarrierConfig(atr_period=14, pt_atr_mult=2.0, sl_atr_mult=1.5, max_holding_bars=10)
    pt, sl, tb = arm_barriers(entry_price=100.0, atr_at_entry=2.0, direction="long", config=cfg, entry_idx=5)
    assert pt == pytest.approx(104.0)
    assert sl == pytest.approx(97.0)
    assert tb == 15  # 5 + 10


@pytest.mark.unit
def test_arm_barriers_short() -> None:
    """Short: PT below entry, SL above (mirror image)."""
    cfg = TripleBarrierConfig(atr_period=14, pt_atr_mult=2.0, sl_atr_mult=1.5, max_holding_bars=10)
    pt, sl, tb = arm_barriers(entry_price=100.0, atr_at_entry=2.0, direction="short", config=cfg, entry_idx=5)
    assert pt == pytest.approx(96.0)
    assert sl == pytest.approx(103.0)
    assert tb == 15


@pytest.mark.unit
def test_arm_barriers_raises_on_zero_entry_price() -> None:
    cfg = TripleBarrierConfig()
    with pytest.raises(ValueError, match="entry_price"):
        arm_barriers(entry_price=0.0, atr_at_entry=1.0, direction="long", config=cfg, entry_idx=0)


@pytest.mark.unit
def test_arm_barriers_raises_on_zero_atr() -> None:
    cfg = TripleBarrierConfig()
    with pytest.raises(ValueError, match="atr_at_entry"):
        arm_barriers(entry_price=100.0, atr_at_entry=0.0, direction="long", config=cfg, entry_idx=0)


@pytest.mark.unit
def test_arm_barriers_raises_on_invalid_direction() -> None:
    cfg = TripleBarrierConfig()
    with pytest.raises(ValueError, match="direction"):
        arm_barriers(entry_price=100.0, atr_at_entry=1.0, direction="sideways", config=cfg, entry_idx=0)


# ---------------------------------------------------------------------------
# find_exit
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_find_exit_long_pt_hit() -> None:
    """Long position; price ramps up → PT barrier hit before SL or time."""
    # Entry at idx 0, price 100. PT=110, SL=95, time barrier idx 20.
    # Bars 1..5 ramp from 101 to 105, bar 6 spikes to 112 → PT hit at idx 6.
    highs = [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 112.0, 113.0, 114.0]
    lows = [100.0, 100.5, 101.5, 102.5, 103.5, 104.5, 110.0, 111.0, 112.0]
    closes = [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 111.0, 112.0, 113.0]

    exit_ = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=0,
        direction="long",
        pt_price=110.0,
        sl_price=95.0,
        time_barrier_idx=20,
    )
    assert exit_ is not None
    assert exit_.exit_idx == 6
    assert exit_.exit_reason == "take_profit"
    assert exit_.exit_price == pytest.approx(110.0)


@pytest.mark.unit
def test_find_exit_long_sl_hit() -> None:
    """Long position; price crashes → SL barrier hit."""
    highs = [100.0, 100.5, 99.0, 96.0, 95.0]
    lows = [100.0, 99.0, 97.0, 94.0, 93.0]
    closes = [100.0, 99.5, 98.0, 95.5, 94.0]

    exit_ = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=0,
        direction="long",
        pt_price=110.0,
        sl_price=95.0,
        time_barrier_idx=20,
    )
    assert exit_ is not None
    # SL=95, low_3=94 → first SL hit at idx 3
    assert exit_.exit_idx == 3
    assert exit_.exit_reason == "stop_loss"
    assert exit_.exit_price == pytest.approx(95.0)


@pytest.mark.unit
def test_find_exit_long_time_barrier() -> None:
    """Long position; price stays flat → time barrier hits at close."""
    highs = [100.0] * 10
    lows = [100.0] * 10
    closes = [100.0] * 10

    exit_ = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=0,
        direction="long",
        pt_price=110.0,
        sl_price=95.0,
        time_barrier_idx=5,
    )
    assert exit_ is not None
    assert exit_.exit_idx == 5
    assert exit_.exit_reason == "time_barrier"
    assert exit_.exit_price == pytest.approx(100.0)


@pytest.mark.unit
def test_find_exit_short_symmetry() -> None:
    """Short trade: PT is below, SL is above. Walk all 3 outcomes."""
    # PT hit (price drops):
    highs = [100.0, 99.0, 98.0, 91.0]
    lows = [100.0, 98.5, 97.5, 89.0]
    closes = [100.0, 99.0, 98.0, 90.0]
    exit_pt = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=0,
        direction="short",
        pt_price=90.0,
        sl_price=105.0,
        time_barrier_idx=20,
    )
    assert exit_pt is not None
    assert exit_pt.exit_reason == "take_profit"
    assert exit_pt.exit_idx == 3

    # SL hit (price rises):
    highs2 = [100.0, 101.0, 102.0, 106.0]
    lows2 = [100.0, 100.5, 101.5, 105.5]
    closes2 = [100.0, 101.0, 102.0, 106.0]
    exit_sl = find_exit(
        highs=highs2,
        lows=lows2,
        closes=closes2,
        entry_idx=0,
        direction="short",
        pt_price=90.0,
        sl_price=105.0,
        time_barrier_idx=20,
    )
    assert exit_sl is not None
    assert exit_sl.exit_reason == "stop_loss"
    assert exit_sl.exit_idx == 3

    # Time barrier (price stays flat):
    highs3 = [100.0] * 6
    lows3 = [100.0] * 6
    closes3 = [100.0] * 6
    exit_t = find_exit(
        highs=highs3,
        lows=lows3,
        closes=closes3,
        entry_idx=0,
        direction="short",
        pt_price=90.0,
        sl_price=110.0,
        time_barrier_idx=4,
    )
    assert exit_t is not None
    assert exit_t.exit_reason == "time_barrier"
    assert exit_t.exit_idx == 4


@pytest.mark.unit
def test_find_exit_both_pt_and_sl_same_candle() -> None:
    """Same-bar PT+SL: conservative — record SL hit (worst case)."""
    # On bar 1: high=111 (>= PT=110) AND low=94 (<= SL=95) → both true.
    highs = [100.0, 111.0]
    lows = [100.0, 94.0]
    closes = [100.0, 100.0]

    exit_ = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=0,
        direction="long",
        pt_price=110.0,
        sl_price=95.0,
        time_barrier_idx=20,
    )
    assert exit_ is not None
    assert exit_.exit_reason == "stop_loss"
    assert exit_.exit_idx == 1
    assert exit_.exit_price == pytest.approx(95.0)


@pytest.mark.unit
def test_find_exit_returns_none_when_no_future_bars() -> None:
    """Defensive: entry on the last candle has no walk-forward bars."""
    highs = [100.0, 101.0]
    lows = [100.0, 100.5]
    closes = [100.0, 101.0]

    # entry_idx == len-1 → no future bar
    exit_ = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=1,
        direction="long",
        pt_price=110.0,
        sl_price=95.0,
        time_barrier_idx=10,
    )
    assert exit_ is None


@pytest.mark.unit
def test_find_exit_records_armed_barriers_for_diagnostics() -> None:
    """The returned :class:`TripleBarrierExit` carries the armed barriers
    so downstream metrics can attribute exits to the volatility regime
    in which they were entered.
    """
    highs = [100.0, 105.0, 112.0]
    lows = [100.0, 102.0, 108.0]
    closes = [100.0, 104.0, 111.0]

    exit_ = find_exit(
        highs=highs,
        lows=lows,
        closes=closes,
        entry_idx=0,
        direction="long",
        pt_price=110.0,
        sl_price=95.0,
        time_barrier_idx=10,
    )
    assert isinstance(exit_, TripleBarrierExit)
    assert exit_.pt_price == pytest.approx(110.0)
    assert exit_.sl_price == pytest.approx(95.0)
    assert exit_.time_barrier_idx == 10
