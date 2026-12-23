"""The stages the registry lets promotion-svc record: two steps to paper trading."""

from __future__ import annotations

import pytest
from strategy_registry_svc.service import is_legal_transition

pytestmark = pytest.mark.unit

LEGACY = ("walk_forward", "wf_validated", "sandbox", "sb_validated", "shadow", "sh_validated")


def test_proposed_may_go_to_backtested() -> None:
    assert is_legal_transition("proposed", "backtested")


def test_proposed_may_go_straight_to_approved() -> None:
    # Trading without the gates records approved from proposed.
    assert is_legal_transition("proposed", "approved")


def test_backtested_moves_to_approved() -> None:
    assert is_legal_transition("backtested", "approved")


@pytest.mark.parametrize("stage", LEGACY)
def test_a_legacy_stage_may_go_to_approved(stage: str) -> None:
    assert is_legal_transition(stage, "approved")


@pytest.mark.parametrize("target", LEGACY)
def test_backtested_may_not_go_to_a_legacy_stage(target: str) -> None:
    assert not is_legal_transition("backtested", target)


def test_nothing_skips_backwards() -> None:
    assert not is_legal_transition("approved", "backtested")


def test_retired_is_reachable_from_any_stage() -> None:
    assert is_legal_transition("backtested", "retired")
