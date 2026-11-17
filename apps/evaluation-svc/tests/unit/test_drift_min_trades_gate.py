"""Unit tests for the min-trades gate on sample-size-sensitive drift flags.

Pins the contract: ``low_sharpe`` and ``low_win_rate`` only fire when
sample size >= ``_DRIFT_MIN_TRADES``. Below that, the flags are
suppressed because the underlying statistics are too noisy to be
trusted at low N.

See docs/runbooks/2026-05-08-overnight-autonomous-work.md §1 for the
carver/cmom incident that motivated this fix — every new strategy
got flagged ``is_degraded=True`` on its first losing trade because
both flags fired immediately.
"""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import _DRIFT_MIN_TRADES, _detect_drift


@pytest.mark.unit
def test_low_sharpe_does_not_fire_below_min_trades() -> None:
    """A wildly negative sharpe with <10 trades does NOT flag low_sharpe."""
    pnls = [-1.0, -2.0, -3.0]
    flags = _detect_drift(
        pnls=pnls,
        sharpe=-50.0,
        win_rate=0.0,
        max_dd_pct=0.5,
        rolling_sharpe_std=None,
    )
    assert "low_sharpe" not in "; ".join(flags)


@pytest.mark.unit
def test_low_win_rate_does_not_fire_below_min_trades() -> None:
    """A win_rate=0 with <10 trades does NOT flag low_win_rate."""
    pnls = [-1.0, -2.0]
    flags = _detect_drift(
        pnls=pnls,
        sharpe=None,
        win_rate=0.0,
        max_dd_pct=0.5,
        rolling_sharpe_std=None,
    )
    assert "low_win_rate" not in "; ".join(flags)


@pytest.mark.unit
def test_low_sharpe_fires_at_min_trades() -> None:
    """At exactly _DRIFT_MIN_TRADES samples, low_sharpe fires."""
    pnls = [-1.0] * _DRIFT_MIN_TRADES
    flags = _detect_drift(
        pnls=pnls,
        sharpe=-2.0,
        win_rate=0.5,  # win_rate above gate so we isolate sharpe
        max_dd_pct=0.5,
        rolling_sharpe_std=None,
    )
    assert any("low_sharpe" in f for f in flags)


@pytest.mark.unit
def test_low_win_rate_fires_at_min_trades() -> None:
    """At exactly _DRIFT_MIN_TRADES samples, low_win_rate fires."""
    pnls = [-1.0] * _DRIFT_MIN_TRADES
    flags = _detect_drift(
        pnls=pnls,
        sharpe=None,  # None so we isolate win_rate
        win_rate=0.0,
        max_dd_pct=0.5,
        rolling_sharpe_std=None,
    )
    assert any("low_win_rate" in f for f in flags)


@pytest.mark.unit
def test_no_drift_with_two_losing_trades() -> None:
    """The carver/cmom incident scenario: 2 losing trades, sharpe<<0,
    win_rate=0. Pre-fix this fired BOTH low_sharpe + low_win_rate →
    is_degraded=True. Post-fix the flags are suppressed."""
    pnls = [-1.0, -2.0]
    flags = _detect_drift(
        pnls=pnls,
        sharpe=-15.0,
        win_rate=0.0,
        max_dd_pct=0.5,
        rolling_sharpe_std=None,
    )
    # is_degraded = len(flags) >= 2 in the caller; expect 0 flags here.
    assert flags == []


@pytest.mark.unit
def test_drawdown_still_fires_below_min_trades() -> None:
    """Drawdown is its own signal, not sample-size-noisy. Still fires
    even when total trades < _DRIFT_MIN_TRADES."""
    pnls = [-100.0]
    flags = _detect_drift(
        pnls=pnls,
        sharpe=None,
        win_rate=0.0,
        max_dd_pct=20.0,  # > 15.0 threshold
        rolling_sharpe_std=None,
    )
    assert any("excessive_drawdown" in f for f in flags)


@pytest.mark.unit
def test_carver_post_full_sample_flags_correctly() -> None:
    """Real carver-ewmac-ada-v1 numbers from the 2026-05-08 incident
    AFTER accumulating ~80 trades. Both sample-size-sensitive flags
    SHOULD fire (the strategy is genuinely degraded)."""
    pnls = [-0.3] * 80  # 80 losing trades
    flags = _detect_drift(
        pnls=pnls,
        sharpe=-15.0,
        win_rate=0.07,  # 7.4% win rate
        max_dd_pct=0.001,
        rolling_sharpe_std=None,
    )
    # Both flags fire at full sample → is_degraded would be True.
    assert any("low_sharpe" in f for f in flags)
    assert any("low_win_rate" in f for f in flags)
