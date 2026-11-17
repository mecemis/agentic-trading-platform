"""Unit tests for the pump_fade family — short overextended small-cap pumps, triple-barrier exit.

The decision this family is built to answer: the NAKED short has crippling variance (std ~25%,
t ~0.66 at n=100) from a fat left tail of squeezes. Routing the SAME signal through the platform's
real ``triple_barrier`` exits should truncate that tail. These tests pin: (1) the entry signal,
(2) the naked baseline reproduces the event-study formula exactly, and (3) a stop genuinely caps
the loss on a continued pump (the whole point).
"""

from __future__ import annotations

import pytest
from backtest_engine_svc.pump_fade import (
    PumpFadeParams,
    detect_pump_fade_signal,
    simulate_pump_fade,
)

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- signal


def test_detect_fires_short_after_pump() -> None:
    # at t=3 the prior bar (t=2, 125) is +25% over t=1 (100) -> short the next close
    closes = [100.0, 100.0, 125.0, 120.0]
    assert detect_pump_fade_signal(closes=closes, quote_volumes=[1e7] * 4, t=3, params=PumpFadeParams()) == "short"


def test_detect_none_without_pump() -> None:
    closes = [100.0, 100.0, 105.0, 104.0]  # prior bar +5% < 20%
    assert detect_pump_fade_signal(closes=closes, quote_volumes=[1e7] * 4, t=3, params=PumpFadeParams()) is None


def test_detect_needs_two_prior_bars() -> None:
    # t<2 cannot look back two closes
    assert (
        detect_pump_fade_signal(closes=[100.0, 130.0], quote_volumes=[1e7, 1e7], t=1, params=PumpFadeParams()) is None
    )


def test_detect_respects_small_cap_volume_band() -> None:
    closes = [100.0, 100.0, 125.0, 120.0]
    params = PumpFadeParams(min_avg_quote_volume=5e6, max_avg_quote_volume=25e6, vol_window_bars=3)
    # trailing avg quote-vol = 50M -> above the small-cap band -> suppressed
    assert detect_pump_fade_signal(closes=closes, quote_volumes=[5e7] * 4, t=3, params=params) is None
    # within the 5-25M band -> fires
    assert detect_pump_fade_signal(closes=closes, quote_volumes=[1e7] * 4, t=3, params=params) == "short"


# --------------------------------------------------------------------------- naked baseline


def test_simulate_naked_reproduces_event_study_formula() -> None:
    # pump at bar2 (+25%); enter short at close[3]=120; time-stop 3 bars -> exit close[6]=90.
    # event-study short return = -(90/120 - 1) - 0.01 cost = +0.25 - 0.01 = +0.24
    closes = [100.0, 100.0, 125.0, 120.0, 118.0, 110.0, 90.0]
    flat = closes[:]
    params = PumpFadeParams(use_barriers=False, time_stop_bars=3, cost_roundtrip=0.01)
    trades = simulate_pump_fade(
        opens=flat, highs=flat, lows=flat, closes=closes, quote_volumes=[1e7] * 7, params=params
    )
    assert len(trades) == 1
    tr = trades[0]
    assert (tr.entry_idx, tr.exit_idx, tr.exit_reason) == (3, 6, "time_barrier")
    assert tr.ret == pytest.approx(0.24, abs=1e-9)


# --------------------------------------------------------------------------- the tail-control property


def _series_with_pump_then(after: list[tuple[float, float, float, float]]) -> dict[str, list[float]]:
    """15 calm warmup bars, a +30% gap-pump bar, a flat entry bar at 130, then ``after`` (o,h,l,c)."""
    bars = [(100.0, 101.0, 99.0, 100.0)] * 15
    bars = bars + [(100.0, 131.0, 100.0, 130.0)]  # idx15 pump: close 100->130
    bars = bars + [(130.0, 131.0, 129.0, 130.0)]  # idx16 entry bar (short opens at close 130)
    bars = bars + after
    return {
        "opens": [b[0] for b in bars],
        "highs": [b[1] for b in bars],
        "lows": [b[2] for b in bars],
        "closes": [b[3] for b in bars],
    }


def test_stop_caps_loss_on_continued_pump() -> None:
    # after entry the pump KEEPS running up: highs blow through the short stop. The barrier'd trade
    # must stop out, and its return must be strictly better (less negative) than the naked short
    # that rides all the way to the top — that is the entire thesis of the study.
    after = [
        (130.0, 160.0, 130.0, 135.0),  # idx17 high 160 breaches short SL (no >20% close jump -> no 2nd entry)
        (135.0, 175.0, 135.0, 150.0),  # idx18
        (150.0, 205.0, 150.0, 200.0),  # idx19 naked rides to 200
    ]
    s = _series_with_pump_then(after)
    qv = [1e7] * len(s["closes"])
    barrier = simulate_pump_fade(
        opens=s["opens"],
        highs=s["highs"],
        lows=s["lows"],
        closes=s["closes"],
        quote_volumes=qv,
        params=PumpFadeParams(use_barriers=True, time_stop_bars=3),
    )
    naked = simulate_pump_fade(
        opens=s["opens"],
        highs=s["highs"],
        lows=s["lows"],
        closes=s["closes"],
        quote_volumes=qv,
        params=PumpFadeParams(use_barriers=False, time_stop_bars=3),
    )
    assert len(barrier) == 1 and len(naked) == 1
    assert barrier[0].exit_reason == "stop_loss"
    assert barrier[0].ret > naked[0].ret  # stop truncates the squeeze tail


def test_take_profit_on_clean_reversion() -> None:
    # after entry the pump reverts down: short profits, exit via take-profit or time barrier, ret > 0
    after = [
        (130.0, 130.0, 110.0, 112.0),  # idx17 low 110 (reverting)
        (112.0, 113.0, 90.0, 95.0),  # idx18
        (95.0, 96.0, 80.0, 85.0),  # idx19
    ]
    s = _series_with_pump_then(after)
    qv = [1e7] * len(s["closes"])
    barrier = simulate_pump_fade(
        opens=s["opens"],
        highs=s["highs"],
        lows=s["lows"],
        closes=s["closes"],
        quote_volumes=qv,
        params=PumpFadeParams(use_barriers=True, time_stop_bars=3),
    )
    assert len(barrier) == 1
    assert barrier[0].exit_reason in ("take_profit", "time_barrier")
    assert barrier[0].ret > 0.0
