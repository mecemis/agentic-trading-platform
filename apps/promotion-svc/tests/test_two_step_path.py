"""Two steps to paper trading: proposed → backtested → approved."""

from __future__ import annotations

import pytest
from promotion_svc.candidates import next_stage

pytestmark = pytest.mark.unit

LEGACY = ("walk_forward", "wf_validated", "sandbox", "sb_validated", "shadow", "sh_validated")


def test_proposed_moves_next_to_backtested() -> None:
    assert next_stage("proposed") == "backtested"


def test_backtested_moves_next_to_approved() -> None:
    assert next_stage("backtested") == "approved"


@pytest.mark.parametrize("stage", LEGACY)
def test_a_legacy_stage_moves_next_to_approved(stage: str) -> None:
    assert next_stage(stage) == "approved"
