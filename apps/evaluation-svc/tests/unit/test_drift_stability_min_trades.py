"""Unit tests for the COHORT-STABILITY min-trades gate added 2026-05-15.

Pins the contract: ``unstable_sharpe`` and ``negative_recent_expectancy``
flags only fire when sample size >= ``_DRIFT_STABILITY_MIN_TRADES`` (50).

Below that threshold, rolling-Sharpe std is dominated by per-trade
variance and "recent 20 trades" may span 1-2+ years on a low-cadence
strategy. Both produce false positives on healthy low-N strategies.

The 2026-05-15 ``example-tsmom-v1-mop-v1`` rollout surfaced this:
42 trades over 5 years, BT Sharpe 3.42, WF cons 0.875 — but the drift
detector flagged is_degraded=true on both checks. The decision-agent's
degraded-gate then blocked the strategy from trading.

The fix raises the floor to 50 for these specific checks while keeping
the original ``_DRIFT_MIN_TRADES=10`` floor for sample-size-sensitive
flags (low_sharpe, low_win_rate).
"""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import (
    _DRIFT_MIN_TRADES,
    _DRIFT_STABILITY_MIN_TRADES,
    _detect_drift,
)


@pytest.mark.unit
def test_stability_floor_is_higher_than_basic_floor() -> None:
    """Cohort-stability checks need more sample than sample-size checks."""
    assert _DRIFT_STABILITY_MIN_TRADES > _DRIFT_MIN_TRADES
    assert _DRIFT_STABILITY_MIN_TRADES == 50  # documented value


@pytest.mark.unit
def test_unstable_sharpe_does_not_fire_below_stability_floor() -> None:
    """Rolling-Sharpe std=10 (very unstable) with <50 trades does NOT fire."""
    pnls = [1.0] * 42  # tsmom-mop-v1's actual trade count
    flags = _detect_drift(
        pnls=pnls,
        sharpe=3.42,
        win_rate=0.5,
        max_dd_pct=10.0,
        rolling_sharpe_std=10.0,  # extremely unstable
    )
    assert "unstable_sharpe" not in "; ".join(flags), (
        f"Expected unstable_sharpe to NOT fire at N=42 (below floor 50). Got flags: {flags}"
    )


@pytest.mark.unit
def test_negative_recent_expectancy_does_not_fire_below_stability_floor() -> None:
    """For a 42-trade strategy, "last 20 trades" spans ~2.5 years of history.
    Negative recent expectancy at this sample size is noise, not signal."""
    # 42 trades with last 20 net-negative — pattern that would fire pre-fix
    pnls = [100.0] * 22 + [-50.0] * 20
    flags = _detect_drift(
        pnls=pnls,
        sharpe=2.5,
        win_rate=0.6,
        max_dd_pct=8.0,
        rolling_sharpe_std=0.5,
    )
    assert "negative_recent_expectancy" not in "; ".join(flags), (
        f"Expected negative_recent_expectancy to NOT fire at N=42. Got flags: {flags}"
    )


@pytest.mark.unit
def test_unstable_sharpe_fires_at_stability_floor() -> None:
    """At exactly _DRIFT_STABILITY_MIN_TRADES samples, unstable_sharpe fires."""
    pnls = [1.0] * _DRIFT_STABILITY_MIN_TRADES
    flags = _detect_drift(
        pnls=pnls,
        sharpe=2.0,
        win_rate=0.5,
        max_dd_pct=10.0,
        rolling_sharpe_std=2.0,
    )
    matching = [f for f in flags if f.startswith("unstable_sharpe")]
    assert len(matching) == 1, (
        f"Expected unstable_sharpe to fire at N={_DRIFT_STABILITY_MIN_TRADES}. Got flags: {flags}"
    )


@pytest.mark.unit
def test_negative_recent_expectancy_fires_at_stability_floor() -> None:
    """50 trades with last 20 net-negative DOES fire negative_recent_expectancy."""
    pnls = [100.0] * 30 + [-50.0] * 20
    flags = _detect_drift(
        pnls=pnls,
        sharpe=1.0,
        win_rate=0.6,
        max_dd_pct=5.0,
        rolling_sharpe_std=0.5,
    )
    matching = [f for f in flags if f.startswith("negative_recent_expectancy")]
    assert len(matching) == 1, (
        f"Expected negative_recent_expectancy to fire at N={_DRIFT_STABILITY_MIN_TRADES}. Got flags: {flags}"
    )


@pytest.mark.unit
def test_basic_flags_still_use_lower_floor() -> None:
    """Sample-size-sensitive flags (low_sharpe, low_win_rate) still fire at
    the lower _DRIFT_MIN_TRADES=10 floor — they're unchanged by this fix."""
    pnls = [1.0] * _DRIFT_MIN_TRADES  # exactly 10 trades
    flags = _detect_drift(
        pnls=pnls,
        sharpe=0.1,  # below 0.5 threshold
        win_rate=0.2,  # below 0.35 threshold
        max_dd_pct=1.0,
        rolling_sharpe_std=0.3,
    )
    flag_str = "; ".join(flags)
    assert "low_sharpe" in flag_str
    assert "low_win_rate" in flag_str
    # Cohort-stability flags should NOT fire at this sample size
    assert "unstable_sharpe" not in flag_str
    assert "negative_recent_expectancy" not in flag_str


@pytest.mark.unit
def test_real_world_mop_v1_signature_doesnt_fire() -> None:
    """Regression test for the exact case that motivated this fix.

    example-tsmom-v1-mop-v1 actual BT signature:
    * 42 trades over 5 years
    * sharpe 3.42
    * win_rate 0.38
    * max_dd 13.7%
    * rolling_sharpe_std 2.31

    This should produce ZERO drift flags (strategy is good).
    """
    # Construct 42 trades; the recent 20 net-positive (consistent with
    # 38% win rate but right-tailed wins)
    pnls = [-100.0] * 25 + [500.0] * 13 + [200.0] * 4  # rough 42-trade profile
    flags = _detect_drift(
        pnls=pnls,
        sharpe=3.42,
        win_rate=0.38,  # ABOVE 0.35 floor — won't fire low_win_rate
        max_dd_pct=13.7,
        rolling_sharpe_std=2.31,
    )
    assert flags == [], f"Expected no drift flags for tsmom-mop-v1 signature, got: {flags}"


@pytest.mark.unit
def test_excessive_drawdown_still_fires_below_stability_floor() -> None:
    """Excessive drawdown >15% fires REGARDLESS of sample size.
    Not gated by either threshold — a real fact even at N=3."""
    pnls = [-100.0, -200.0, -300.0]
    flags = _detect_drift(
        pnls=pnls,
        sharpe=-1.0,
        win_rate=0.0,
        max_dd_pct=20.0,
        rolling_sharpe_std=None,
    )
    matching = [f for f in flags if f.startswith("excessive_drawdown")]
    assert len(matching) == 1
