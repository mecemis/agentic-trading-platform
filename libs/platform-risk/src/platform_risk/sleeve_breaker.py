"""Per-sleeve drawdown circuit-breaker — pure decision logic.

Spec: ``docs/runbooks/2026-05-24-per-sleeve-drawdown-circuit-breaker-spec.md``.

A *sleeve* is a bucket / family-group sharing a risk budget (e.g. the dynamic
bucket = the VSC basket). This breaker acts on the sleeve's REALISED drawdown
in REAL TIME — the layer the existing controls miss:

* the per-strategy ``drawdown_scaler`` is per-strategy, snapshot-slow, size-only;
* the B2 gate is stress-index (leading), not realised-loss;
* the watchdog is a per-strategy terminal backstop.

State machine (size multiplier in parens)::

    ARMED (1.0) → WARN (0.5) → DERISK (0.25) → HALTED (0.0, flatten + block)

Soft states (ARMED/WARN/DERISK) are a memoryless function of the current DD
band, so they auto-recover. **HALTED is sticky**: it clears only when the DD
has recovered below ``rearm_below`` AND a cooldown has elapsed AND the operator
acknowledges — matching the platform posture that terminal risk actions don't
auto-reverse without review. ``flatten`` fires only on the *transition into*
HALTED (not while already halted), so positions aren't repeatedly re-closed.

This module is pure (no I/O, no clock) — the caller supplies the sleeve DD and
``hours_since_halt``. Service wiring (sleeve-equity aggregation, publishing the
DD feed, issuing flatten close-intents through the risk→execution path) is out
of scope and lives in ``portfolio-state-svc`` / ``position-sizing-agent`` per
the spec. Stdlib only, matching ``buckets.py`` / ``deflated_sharpe.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SleeveBreakerState = Literal["armed", "warn", "derisk", "halted"]

_VALID_STATES: tuple[SleeveBreakerState, ...] = ("armed", "warn", "derisk", "halted")
_SIZE_MULTIPLIER: dict[SleeveBreakerState, float] = {
    "armed": 1.0,
    "warn": 0.5,
    "derisk": 0.25,
    "halted": 0.0,
}


@dataclass(frozen=True)
class SleeveBreakerThresholds:
    """Sleeve-level (levered) drawdown thresholds, all in percent.

    Defaults are the proposal's starting values for a ~5×-levered VSC sleeve
    (vs ~1.3% BT expectation). Operator-tunable.

    * ``warn_at`` — step to 0.5× size.
    * ``derisk_at`` — step to 0.25× size.
    * ``halt_at`` — flatten the sleeve and block new entries.
    * ``rearm_below`` — HALTED clears only once DD recovers below this.
    * ``cooldown_hours`` — minimum time in HALTED before re-arm is allowed.
    """

    warn_at: float = 3.0
    derisk_at: float = 5.0
    halt_at: float = 8.0
    rearm_below: float = 2.0
    cooldown_hours: float = 24.0

    def __post_init__(self) -> None:
        if not (self.warn_at < self.derisk_at < self.halt_at):
            raise ValueError(
                f"thresholds must be strictly increasing: warn_at={self.warn_at} < "
                f"derisk_at={self.derisk_at} < halt_at={self.halt_at}"
            )
        if self.warn_at <= 0:
            raise ValueError(f"warn_at must be > 0, got {self.warn_at}")
        if not (0.0 <= self.rearm_below < self.warn_at):
            raise ValueError(
                f"rearm_below must satisfy 0 <= rearm_below < warn_at; "
                f"got rearm_below={self.rearm_below}, warn_at={self.warn_at}"
            )
        if self.cooldown_hours < 0:
            raise ValueError(f"cooldown_hours must be >= 0, got {self.cooldown_hours}")


@dataclass(frozen=True)
class SleeveBreakerDecision:
    """Outcome of one breaker evaluation.

    * ``state`` — the new breaker state.
    * ``size_multiplier`` — factor to apply to sleeve position sizing.
    * ``flatten`` — True ONLY on the transition into HALTED (close existing
      sleeve positions via the normal risk→execution path).
    * ``block_new_entries`` — True while HALTED.
    * ``reason`` — audit string.
    """

    state: SleeveBreakerState
    size_multiplier: float
    flatten: bool
    block_new_entries: bool
    reason: str


def _band(drawdown_pct: float, t: SleeveBreakerThresholds) -> SleeveBreakerState:
    """The state implied purely by the current drawdown band."""
    if drawdown_pct >= t.halt_at:
        return "halted"
    if drawdown_pct >= t.derisk_at:
        return "derisk"
    if drawdown_pct >= t.warn_at:
        return "warn"
    return "armed"


def _decide(state: SleeveBreakerState, flatten: bool, reason: str) -> SleeveBreakerDecision:
    return SleeveBreakerDecision(
        state=state,
        size_multiplier=_SIZE_MULTIPLIER[state],
        flatten=flatten,
        block_new_entries=state == "halted",
        reason=reason,
    )


def evaluate_sleeve_breaker(
    *,
    sleeve_dd_pct: float,
    prior_state: SleeveBreakerState = "armed",
    thresholds: SleeveBreakerThresholds | None = None,
    hours_since_halt: float = 0.0,
    operator_rearm_ack: bool = False,
) -> SleeveBreakerDecision:
    """Evaluate the breaker for one sleeve.

    Args:
        sleeve_dd_pct: current sleeve drawdown (percent; negatives clamped to 0).
        prior_state: the breaker's state before this evaluation.
        thresholds: band thresholds (defaults to ``SleeveBreakerThresholds()``).
        hours_since_halt: hours elapsed since entering HALTED (only used when
            ``prior_state == "halted"`` for the cooldown check).
        operator_rearm_ack: operator acknowledgement to re-arm from HALTED.

    Raises:
        ValueError: if ``prior_state`` is not a valid state.
    """
    if prior_state not in _VALID_STATES:
        raise ValueError(f"invalid prior_state:{prior_state}; valid={_VALID_STATES}")
    t = thresholds or SleeveBreakerThresholds()
    dd = max(0.0, sleeve_dd_pct)

    # Sticky HALT — clears only when DD recovered AND cooldown elapsed AND ack.
    if prior_state == "halted":
        can_rearm = dd < t.rearm_below and hours_since_halt >= t.cooldown_hours and operator_rearm_ack
        if not can_rearm:
            return _decide(
                "halted",
                False,
                f"HALTED held: dd={dd:.2f}% (re-arm needs dd<{t.rearm_below}%, "
                f"cooldown {hours_since_halt:.1f}/{t.cooldown_hours}h, ack={operator_rearm_ack})",
            )
        # Re-arm: dd < rearm_below < warn_at, so the band is necessarily ARMED.
        new_state = _band(dd, t)
        return _decide(new_state, False, f"re-armed → {new_state}: dd={dd:.2f}% < rearm_below {t.rearm_below}%")

    # Non-halted: state is a pure function of the current DD band.
    new_state = _band(dd, t)
    flatten = new_state == "halted"  # transition into HALTED from a non-halted prior
    reason = f"{new_state}: dd={dd:.2f}% (warn@{t.warn_at} derisk@{t.derisk_at} halt@{t.halt_at})" + (
        " → FLATTEN" if flatten else ""
    )
    return _decide(new_state, flatten, reason)


__all__ = [
    "SleeveBreakerDecision",
    "SleeveBreakerState",
    "SleeveBreakerThresholds",
    "evaluate_sleeve_breaker",
]
