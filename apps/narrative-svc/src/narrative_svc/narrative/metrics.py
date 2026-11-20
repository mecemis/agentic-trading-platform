"""Narrative metrics and lifecycle classification.

Pure, deterministic functions over numeric series. The lifecycle classifier maps
a feature bundle to a stage using documented, versioned thresholds — no model,
no randomness, fully testable. Tune thresholds via ``LifecycleThresholds``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


def momentum(series: list[float], window: int) -> float | None:
    """Return over the last ``window`` steps: series[-1]/series[-1-window] - 1."""
    if len(series) < window + 1 or series[-1 - window] == 0:
        return None
    return series[-1] / series[-1 - window] - 1.0


def acceleration(series: list[float], window: int) -> float | None:
    """Change in growth (2nd derivative): recent window-growth minus prior."""
    if len(series) < 2 * window + 1:
        return None
    recent = momentum(series, window)
    prior = momentum(series[:-window], window)
    if recent is None or prior is None:
        return None
    return recent - prior


def drawdown_from_peak(series: list[float], lookback: int) -> float:
    """How far below the trailing peak (0 = at peak, 0.2 = 20% below)."""
    if not series:
        return 0.0
    window = series[-lookback:]
    peak = max(window)
    if peak == 0:
        return 0.0
    return 1.0 - series[-1] / peak


def percentile_rank(value: float, population: list[float]) -> float:
    """Fraction of the population <= value (cross-sectional strength)."""
    if not population:
        return 0.0
    return sum(1 for p in population if p <= value) / len(population)


class LifecycleStage(StrEnum):
    EMERGING = "emerging"
    ACCELERATING = "accelerating"
    MANIA = "mania"
    EXHAUSTION = "exhaustion"
    ROTATION = "rotation"
    DORMANT = "dormant"


@dataclass(frozen=True)
class LifecycleFeatures:
    strength: float  # 0..1 cross-sectional percentile of attention
    momentum: float  # recent growth rate (e.g. ~30d return)
    acceleration: float  # change in growth (2nd derivative), +/-
    drawdown_from_peak: float  # 0..1


@dataclass(frozen=True)
class LifecycleThresholds:
    mania_strength: float = 0.85
    mania_momentum: float = 0.80
    rotation_momentum: float = -0.15
    rotation_drawdown: float = 0.30
    exhaustion_strength: float = 0.40
    exhaustion_drawdown: float = 0.15
    accelerating_strength: float = 0.50


DEFAULT_THRESHOLDS = LifecycleThresholds()


def classify_lifecycle(f: LifecycleFeatures, t: LifecycleThresholds = DEFAULT_THRESHOLDS) -> LifecycleStage:
    """Map a feature bundle to a lifecycle stage. Precedence is intentional:
    froth first, then flows-leaving, then rolling-over, then healthy uptrend."""
    if f.strength >= t.mania_strength and f.momentum >= t.mania_momentum:
        return LifecycleStage.MANIA
    if f.momentum <= t.rotation_momentum and f.drawdown_from_peak >= t.rotation_drawdown:
        return LifecycleStage.ROTATION
    if f.strength >= t.exhaustion_strength and f.acceleration < 0 and f.drawdown_from_peak >= t.exhaustion_drawdown:
        return LifecycleStage.EXHAUSTION
    if f.strength >= t.accelerating_strength and f.momentum > 0 and f.acceleration >= 0:
        return LifecycleStage.ACCELERATING
    if f.momentum > 0:
        return LifecycleStage.EMERGING
    return LifecycleStage.DORMANT
