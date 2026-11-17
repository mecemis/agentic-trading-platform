"""Tests for bounded max-drawdown.

A drawdown is a fraction of peak equity and cannot exceed 100% — you cannot
lose more than everything. The old computation divided by peak without a floor,
so a negative-equity curve (the leverage-without-liquidation artifact that
produced -3578% in the exit/leverage studies) reported impossible drawdowns.
``compute_max_drawdown_pct`` now delegates to the canonical
``platform_risk.max_drawdown_fraction`` and is bounded to [0, 100].
"""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import compute_max_drawdown_pct

pytestmark = pytest.mark.unit


def test_normal_partial_drawdown_unchanged() -> None:
    # peak 100 → trough 80 = 20% DD (behaviour preserved for ≤100% curves).
    assert compute_max_drawdown_pct([100.0, 80.0, 90.0]) == pytest.approx(20.0)


def test_monotonic_increase_is_zero() -> None:
    assert compute_max_drawdown_pct([100.0, 110.0, 120.0]) == pytest.approx(0.0)


def test_short_curve_is_zero() -> None:
    assert compute_max_drawdown_pct([100.0]) == pytest.approx(0.0)
    assert compute_max_drawdown_pct([]) == pytest.approx(0.0)


def test_full_ruin_is_capped_at_100() -> None:
    assert compute_max_drawdown_pct([100.0, 50.0, 0.0]) == pytest.approx(100.0)


def test_negative_equity_artifact_is_bounded_at_100() -> None:
    # The -3578% class of artifact: leverage applied without a liquidation
    # floor drove cumulative equity deeply negative. DD must clamp to 100%.
    assert compute_max_drawdown_pct([100.0, -3578.0]) == pytest.approx(100.0)
    assert compute_max_drawdown_pct([1000.0, 500.0, -200.0]) == pytest.approx(100.0)
