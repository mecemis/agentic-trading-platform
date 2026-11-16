"""The level plan: arithmetic on numbers the row already carries.

The tests that matter here are the two that encode a research finding rather
than a formula — the entry is the signal close (not a confirmation break) and
the stop is never allowed inside the quiet-bar distance. Both come from the
studies cited in ``levels.py``, and a regression on either would ship a plan
that contradicts what this repo measured.
"""

from __future__ import annotations

import pytest
from market_data_svc.squeeze.levels import (
    BASIS_QUIET_FLOOR,
    BASIS_SIGNAL_CLOSE,
    BASIS_WINDOW_EXTREME,
    LOSING_STOP_ATR,
    build_plan,
    plan_from_evidence,
    plan_payload,
)

pytestmark = pytest.mark.unit

#: A crypto-shaped cell: threshold 10%, median 14.2%, p75 18.8%, quiet 3.5%.
MOVE = {
    "threshold_pct": 10.0,
    "typical_pct": 14.2,
    "low_pct": 11.7,
    "high_pct": 18.8,
    "quiet_pct": 3.5,
}


def test_entry_is_the_signal_close_not_the_trigger_break() -> None:
    """The confirmed-entry study: waiting for the break cost 120-237 bps."""
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, trigger_price=104.0)

    assert plan is not None
    assert plan.entry.price == 100.0
    assert plan.entry.basis == BASIS_SIGNAL_CLOSE
    # The break level is still reported — as a landmark, on its own field.
    assert plan.trigger is not None
    assert plan.trigger.price == 104.0
    assert plan.trigger.pct_from_entry == pytest.approx(4.0)


def test_short_squeeze_targets_sit_above_the_entry() -> None:
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, invalidation_price=94.0)

    assert plan is not None
    assert [t.price for t in plan.targets] == [110.0, 114.2, 118.8]
    assert plan.stop.price == 94.0
    assert all(t.price > plan.entry.price for t in plan.targets)


def test_long_flush_mirrors_every_level() -> None:
    """A long flush pays going DOWN: stop above, targets below, same numbers."""
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="long", move=MOVE, invalidation_price=106.0)

    assert plan is not None
    assert [t.price for t in plan.targets] == [90.0, 85.8, 81.2]
    assert plan.stop.price == 106.0
    # Distances stay positive-toward-target in both directions, so a long plan
    # never reads as though its stop were the profitable side.
    assert plan.stop.pct_from_entry < 0
    assert all(t.pct_from_entry > 0 for t in plan.targets)


def test_a_structural_stop_inside_the_measured_floor_is_widened() -> None:
    """The H0 study's 1-ATR stop was taken out by noise before its target."""
    # 98.0 is 2% away; the floor is max(quiet 3.5%, 1 ATR = 5%) = 5%.
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, invalidation_price=98.0)

    assert plan is not None
    assert plan.stop.price == pytest.approx(95.0)
    assert plan.stop.basis == BASIS_QUIET_FLOOR
    assert plan.stop_floor_applied is True


def test_the_floor_is_never_tighter_than_the_stop_measured_losing() -> None:
    """The whole point of the floor. At the label's own max(2xATR, 5%)
    threshold the quiet-bar distance is ~0.70 ATR — tighter than the 1-ATR stop
    the study watched fail — so the ATR clause has to be the one that binds."""
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE)

    assert plan is not None
    assert plan.stop_atr_multiple is not None
    assert plan.stop_atr_multiple >= LOSING_STOP_ATR


def test_the_quiet_distance_wins_where_it_is_the_wider_of_the_two() -> None:
    """Not an ATR floor wearing a quiet-bar label: on a symbol whose quiet-bar
    travel exceeds 1 ATR, that is the number that binds."""
    wide_quiet = {**MOVE, "quiet_pct": 8.0}
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=wide_quiet)

    assert plan is not None
    assert plan.stop.price == pytest.approx(92.0)


def test_a_structural_stop_beyond_the_floor_is_left_alone() -> None:
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, invalidation_price=94.0)

    assert plan is not None
    assert plan.stop.basis == BASIS_WINDOW_EXTREME
    assert plan.stop_floor_applied is False


def test_missing_structural_level_falls_back_to_the_floor() -> None:
    """Snapshots written before the anchors shipped still get a stop."""
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE)

    assert plan is not None
    assert plan.stop.basis == BASIS_QUIET_FLOOR
    assert plan.stop.price == pytest.approx(95.0)


def test_stop_distance_is_reported_in_atr() -> None:
    """1 ATR is the distance the study measured losing, so it has to be visible."""
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, invalidation_price=94.0)

    assert plan is not None
    assert plan.stop_atr_multiple == pytest.approx(1.2)  # 6.0 away / 5.0 ATR


def test_risk_reward_is_measured_against_the_typical_target() -> None:
    plan = build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, invalidation_price=94.0)

    assert plan is not None
    assert plan.risk_reward == pytest.approx(14.2 / 6.0, abs=0.01)


def test_no_conditional_move_means_no_plan() -> None:
    """A plan with an entry and a stop but no target is a different object."""
    assert build_plan(last_close=100.0, atr_pct=5.0, direction="short", move=None) is None
    assert build_plan(last_close=100.0, atr_pct=5.0, direction="short", move={"threshold_pct": 10.0}) is None
    assert build_plan(last_close=0.0, atr_pct=5.0, direction="short", move=MOVE) is None


def test_payload_carries_every_level_with_its_basis() -> None:
    payload = plan_payload(
        last_close=100.0, atr_pct=5.0, direction="short", move=MOVE, invalidation_price=94.0, trigger_price=104.0
    )

    assert payload is not None
    assert payload["entry"]["basis"] == BASIS_SIGNAL_CLOSE
    assert payload["trigger"]["price"] == 104.0
    assert [t["basis"] for t in payload["targets"]] == [
        "event_threshold",
        "conditional_typical",
        "conditional_high",
    ]
    assert payload["horizon_hours"] == 24


def test_plan_from_evidence_reads_the_persisted_snapshot() -> None:
    """The ranked table rebuilds the plan from what the sweep wrote."""
    evidence = {
        "last_close": 100.0,
        "features": {"atr_pct": 5.0, "trigger_price": 104.0},
        "tape": {"invalidation_price": 94.0},
    }

    payload = plan_from_evidence(evidence, direction="short", move=MOVE)

    assert payload is not None
    assert payload["entry"]["price"] == 100.0
    assert payload["stop"]["price"] == 94.0
    assert payload["trigger"]["price"] == 104.0


def test_plan_from_evidence_survives_a_pre_anchor_snapshot() -> None:
    evidence = {"last_close": 100.0, "features": {"atr_pct": 5.0}, "tape": {}}

    payload = plan_from_evidence(evidence, direction="short", move=MOVE)

    assert payload is not None
    assert payload["trigger"] is None
    assert payload["stop"]["basis"] == BASIS_QUIET_FLOOR
