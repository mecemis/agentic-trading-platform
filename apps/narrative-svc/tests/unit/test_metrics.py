"""Narrative metrics + lifecycle classification (pure, deterministic, versioned)."""

from __future__ import annotations

import pytest
from narrative_svc.narrative.metrics import (
    LifecycleFeatures,
    LifecycleStage,
    acceleration,
    classify_lifecycle,
    drawdown_from_peak,
    momentum,
    percentile_rank,
)


@pytest.mark.unit
def test_momentum_is_window_return() -> None:
    assert momentum([100, 110, 121], window=1) == pytest.approx(0.1)
    assert momentum([100, 200], window=1) == pytest.approx(1.0)


@pytest.mark.unit
def test_momentum_none_when_insufficient() -> None:
    assert momentum([100], window=1) is None


@pytest.mark.unit
def test_acceleration_positive_when_growth_increasing() -> None:
    assert acceleration([100, 110, 132], window=1) > 0  # +10% then +20%


@pytest.mark.unit
def test_acceleration_negative_when_growth_slowing() -> None:
    assert acceleration([100, 120, 126], window=1) < 0  # +20% then +5%


@pytest.mark.unit
def test_drawdown_from_peak() -> None:
    assert drawdown_from_peak([100, 80], lookback=2) == pytest.approx(0.2)
    assert drawdown_from_peak([100, 100], lookback=2) == pytest.approx(0.0)


@pytest.mark.unit
def test_percentile_rank() -> None:
    assert percentile_rank(5, [1, 2, 3, 4, 5]) == pytest.approx(1.0)
    assert percentile_rank(3, [1, 2, 3, 4, 5]) == pytest.approx(0.6)


@pytest.mark.unit
@pytest.mark.parametrize(
    "feat,expected",
    [
        (LifecycleFeatures(0.6, 0.30, 0.05, 0.02), LifecycleStage.ACCELERATING),
        (LifecycleFeatures(0.3, 0.15, 0.04, 0.00), LifecycleStage.EMERGING),
        (LifecycleFeatures(0.95, 1.20, -0.05, 0.00), LifecycleStage.MANIA),
        (LifecycleFeatures(0.7, -0.05, -0.10, 0.20), LifecycleStage.EXHAUSTION),
        (LifecycleFeatures(0.4, -0.30, -0.05, 0.50), LifecycleStage.ROTATION),
        (LifecycleFeatures(0.1, -0.02, 0.00, 0.30), LifecycleStage.DORMANT),
    ],
)
def test_classify_lifecycle(feat: LifecycleFeatures, expected: LifecycleStage) -> None:
    assert classify_lifecycle(feat) == expected
