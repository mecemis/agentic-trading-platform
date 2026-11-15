"""Tests for the per-sleeve drawdown circuit-breaker decision logic.

Spec: docs/runbooks/2026-05-24-per-sleeve-drawdown-circuit-breaker-spec.md
Pure state-machine decision; service wiring (sleeve-equity aggregation,
flatten via close-intents) lives elsewhere and is out of scope here.
"""

from __future__ import annotations

import pytest

from platform_risk.sleeve_breaker import (
    SleeveBreakerDecision,
    SleeveBreakerThresholds,
    evaluate_sleeve_breaker,
)

pytestmark = pytest.mark.unit


# --- soft bands (memoryless in current DD) ---------------------------------


def test_armed_below_warn() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=1.0, prior_state="armed")
    assert d.state == "armed"
    assert d.size_multiplier == 1.0
    assert d.flatten is False
    assert d.block_new_entries is False


def test_warn_band() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=3.5, prior_state="armed")
    assert d.state == "warn"
    assert d.size_multiplier == 0.5
    assert d.flatten is False
    assert d.block_new_entries is False


def test_derisk_band_allows_quarter_size_entries() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=6.0, prior_state="warn")
    assert d.state == "derisk"
    assert d.size_multiplier == 0.25
    assert d.block_new_entries is False


def test_negative_dd_clamped_to_armed() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=-1.0, prior_state="armed")
    assert d.state == "armed"
    assert d.size_multiplier == 1.0


def test_exactly_warn_at_is_warn() -> None:
    assert evaluate_sleeve_breaker(sleeve_dd_pct=3.0, prior_state="armed").state == "warn"


def test_exactly_halt_at_is_halted() -> None:
    assert evaluate_sleeve_breaker(sleeve_dd_pct=8.0, prior_state="armed").state == "halted"


# --- HALT entry + flatten semantics ----------------------------------------


def test_halt_entry_from_armed_sets_flatten_and_block() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=9.0, prior_state="armed")
    assert d.state == "halted"
    assert d.size_multiplier == 0.0
    assert d.flatten is True
    assert d.block_new_entries is True


def test_halt_entry_from_derisk_sets_flatten() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=8.5, prior_state="derisk")
    assert d.state == "halted"
    assert d.flatten is True


def test_staying_halted_does_not_reflatten() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=9.0, prior_state="halted")
    assert d.state == "halted"
    assert d.flatten is False
    assert d.block_new_entries is True


# --- HALT stickiness + re-arm (hysteresis) ---------------------------------


def test_halt_sticky_without_operator_ack() -> None:
    d = evaluate_sleeve_breaker(
        sleeve_dd_pct=1.0, prior_state="halted", hours_since_halt=48.0, operator_rearm_ack=False
    )
    assert d.state == "halted"


def test_halt_sticky_when_cooldown_not_met() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=1.0, prior_state="halted", hours_since_halt=1.0, operator_rearm_ack=True)
    assert d.state == "halted"


def test_halt_sticky_when_dd_above_rearm_threshold() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=2.5, prior_state="halted", hours_since_halt=48.0, operator_rearm_ack=True)
    assert d.state == "halted"


def test_rearm_when_all_conditions_met() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=1.0, prior_state="halted", hours_since_halt=48.0, operator_rearm_ack=True)
    assert d.state == "armed"
    assert d.size_multiplier == 1.0
    assert d.flatten is False
    assert d.block_new_entries is False


# --- soft auto-recovery ----------------------------------------------------


def test_derisk_steps_back_to_warn() -> None:
    assert evaluate_sleeve_breaker(sleeve_dd_pct=3.5, prior_state="derisk").state == "warn"


def test_warn_steps_back_to_armed() -> None:
    assert evaluate_sleeve_breaker(sleeve_dd_pct=0.5, prior_state="warn").state == "armed"


# --- validation ------------------------------------------------------------


def test_thresholds_must_be_ordered() -> None:
    with pytest.raises(ValueError):
        SleeveBreakerThresholds(warn_at=5.0, derisk_at=3.0, halt_at=8.0)


def test_rearm_below_must_be_under_warn() -> None:
    with pytest.raises(ValueError):
        SleeveBreakerThresholds(warn_at=3.0, rearm_below=3.0)


def test_warn_at_must_be_positive() -> None:
    with pytest.raises(ValueError):
        SleeveBreakerThresholds(warn_at=0.0)


def test_negative_cooldown_raises() -> None:
    with pytest.raises(ValueError):
        SleeveBreakerThresholds(cooldown_hours=-1.0)


def test_invalid_prior_state_raises() -> None:
    with pytest.raises(ValueError):
        evaluate_sleeve_breaker(sleeve_dd_pct=1.0, prior_state="bogus")  # type: ignore[arg-type]


def test_decision_is_frozen_dataclass_with_reason() -> None:
    d = evaluate_sleeve_breaker(sleeve_dd_pct=9.0, prior_state="armed")
    assert isinstance(d, SleeveBreakerDecision)
    assert isinstance(d.reason, str) and d.reason
    with pytest.raises(Exception):
        d.state = "armed"  # type: ignore[misc]
