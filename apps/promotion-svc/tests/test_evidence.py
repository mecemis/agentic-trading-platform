"""What counts as evidence for a registry strategy's next stage.

promotion-svc reads the evidence itself from backtest-engine, so a caller
can name a run but not supply its numbers. A run counts only if it is a
completed run of this strategy with its own parameters, on a market it
trades, not already used for an earlier stage.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from promotion_svc.evidence import (
    StageOutOfSyncError,
    evidence_problems,
    period_sharpe,
    registry_steps,
)

from platform_models.enums import PromotionStage

pytestmark = pytest.mark.unit

STRATEGY: dict[str, Any] = {
    "strategy_id": "my-breakout-v1",
    "family": "breakout",
    "parameters": {"volume_ratio_threshold": 2.0},
    "symbols": ["ETH-USDT"],
    "intervals": ["1h"],
    "current_stage": "proposed",
}


def _job(**overrides: Any) -> dict[str, Any]:
    job = {
        "job_id": "job-1",
        "strategy_id": "my-breakout-v1",
        "status": "completed",
        "symbol": "ETH-USDT",
        "interval": "1h",
        "is_research_override": False,
        "overrides": None,
        "config_snapshot": {"volume_ratio_threshold": 2.0},
    }
    return {**job, **overrides}


TRADES = [{"direction": "long", "entry_price": 1, "exit_price": 2, "quantity": 1, "pnl": 1}]


def test_a_completed_run_of_the_strategy_with_its_own_parameters_counts() -> None:
    assert evidence_problems(STRATEGY, _job(), TRADES, used_job_ids=set()) == []


@pytest.mark.parametrize(
    ("job", "fragment"),
    [
        (_job(status="running"), "not completed"),
        (_job(strategy_id="other-v1"), "another strategy"),
        (_job(is_research_override=True, overrides={"volume_ratio_threshold": 3.0}), "overrides"),
        (_job(config_snapshot={"volume_ratio_threshold": 1.5}), "parameters"),
        (_job(symbol="BTC-USDT"), "BTC-USDT"),
        (_job(interval="4h"), "4h"),
    ],
)
def test_a_run_that_is_not_this_strategy_as_defined_does_not_count(job: dict[str, Any], fragment: str) -> None:
    problems = evidence_problems(STRATEGY, job, TRADES, used_job_ids=set())
    assert len(problems) == 1
    assert fragment in problems[0]


def test_a_run_already_used_for_an_earlier_stage_does_not_count_again() -> None:
    problems = evidence_problems(STRATEGY, _job(), TRADES, used_job_ids={"job-1"})
    assert problems == ["run job-1 is already the evidence for an earlier stage; run another window"]


def test_a_run_with_no_closed_trades_does_not_count() -> None:
    assert evidence_problems(STRATEGY, _job(), [], used_job_ids=set()) == ["run job-1 closed no trades"]


def test_registry_steps_record_one_stage_up_to_the_target() -> None:
    assert registry_steps("proposed", PromotionStage.BACKTESTED) == ["backtested"]
    assert registry_steps("sh_validated", PromotionStage.APPROVED) == ["approved"]
    assert registry_steps("backtested", PromotionStage.BACKTESTED) == []


def test_a_legacy_stage_is_never_written() -> None:
    # A candidate left at a legacy stage brings the registry along at its next step.
    assert registry_steps("backtested", PromotionStage.WF_VALIDATED) == []


@pytest.mark.parametrize("registry_stage", ["retired", "approved", "nonsense"])
def test_a_registry_stage_past_the_candidate_or_off_the_path_is_out_of_sync(registry_stage: str) -> None:
    with pytest.raises(StageOutOfSyncError):
        registry_steps(registry_stage, PromotionStage.BACKTESTED)


def test_period_sharpe_is_the_gate_sharpe_without_annualization() -> None:
    trades = [{"direction": "long", "entry_price": 1, "exit_price": 1, "quantity": 1, "pnl": p} for p in (50, -20, 40)]
    sharpe = period_sharpe(trades, initial_capital=1000.0)
    returns = [50 / 1000, -20 / 1050, 40 / 1030]
    mean = sum(returns) / 3
    std = math.sqrt(sum((r - mean) ** 2 for r in returns) / 2)
    assert sharpe == pytest.approx(mean / std)


def test_period_sharpe_is_none_without_enough_trades() -> None:
    assert period_sharpe(TRADES, initial_capital=1000.0) is None


LEGACY = ("walk_forward", "wf_validated", "sandbox", "sb_validated", "shadow", "sh_validated")


def test_registry_steps_from_backtested_is_approved_only() -> None:
    assert registry_steps("backtested", PromotionStage.APPROVED) == ["approved"]


def test_registry_steps_from_proposed_to_approved_is_one_write() -> None:
    assert registry_steps("proposed", PromotionStage.APPROVED) == ["approved"]


@pytest.mark.parametrize("stage", LEGACY)
def test_registry_steps_from_a_legacy_stage_is_approved_only(stage: str) -> None:
    assert registry_steps(stage, PromotionStage.APPROVED) == ["approved"]


def test_registry_steps_past_the_target_is_out_of_sync() -> None:
    with pytest.raises(StageOutOfSyncError):
        registry_steps("approved", PromotionStage.BACKTESTED)
