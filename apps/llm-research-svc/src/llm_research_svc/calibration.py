"""Calibration math for shadow-mode research signals.

The shadow evaluator asks a binary question per signal: *did the risk the
signal warned about actually materialize within its horizon?* For a reduce-only
(bearish) signal, the risk materializes iff price fell by at least the adverse
threshold over the horizon. We then score the signal's stated ``confidence``
against that binary outcome with the Brier score — the mean squared error of a
probabilistic forecast. Lower is better; a well-calibrated confidence tracks
realized frequency.

All pure functions — no I/O — so calibration is fully unit-testable.
"""

from __future__ import annotations


def adverse_move_occurred(*, ref_price: float, low_over_horizon: float, threshold_pct: float) -> bool:
    """True iff price dropped at least ``threshold_pct`` below ``ref_price``.

    ``ref_price`` is the price at/around ``observed_at``; ``low_over_horizon``
    is the lowest price seen through the horizon end. A reduce-only signal is
    "right" when a meaningful adverse (downward) move occurred.
    """
    if ref_price <= 0:
        return False
    drawdown = (low_over_horizon - ref_price) / ref_price
    return drawdown <= -abs(threshold_pct)


def realized_drawdown(*, ref_price: float, low_over_horizon: float) -> float:
    """Signed worst drawdown over the horizon (<= 0 for a drop)."""
    if ref_price <= 0:
        return 0.0
    return (low_over_horizon - ref_price) / ref_price


def brier_score(confidence: float, adverse: bool) -> float:
    """Per-signal Brier: (confidence - outcome)^2, outcome in {0,1}."""
    outcome = 1.0 if adverse else 0.0
    return (confidence - outcome) ** 2


def aggregate_brier(pairs: list[tuple[float, bool]]) -> float | None:
    """Mean Brier over (confidence, adverse) pairs. None if empty."""
    if not pairs:
        return None
    return sum(brier_score(c, a) for c, a in pairs) / len(pairs)
