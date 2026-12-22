"""What counts as evidence for a registry strategy's next stage.

promotion-svc reads a backtest run itself from backtest-engine; the caller
names the run and nothing else. These pure checks decide whether that run is
this strategy as the registry defines it, and which registry stages to record
once the gates pass.
"""

from __future__ import annotations

import math
from typing import Any

from evaluation_svc.metrics import evaluate_trades, parse_trades

from platform_models.enums import PromotionStage

#: The registry's stages in order. It has a running stage before each
#: validated one (walk_forward → wf_validated, ...); a candidate moves straight
#: to the validated stage, so recording it in the registry walks both.
REGISTRY_ORDER: tuple[str, ...] = (
    PromotionStage.PROPOSED,
    PromotionStage.BACKTESTED,
    PromotionStage.WALK_FORWARD,
    PromotionStage.WF_VALIDATED,
    PromotionStage.SANDBOX,
    PromotionStage.SB_VALIDATED,
    PromotionStage.SHADOW,
    PromotionStage.SH_VALIDATED,
    PromotionStage.APPROVED,
    PromotionStage.LIVE,
)

#: evaluate_trades annualizes Sharpe by this; the DSR cohort needs it per period.
_GATE_ANNUALIZATION = 252.0


class StageOutOfSyncError(ValueError):
    """The registry's stage is not on the way to the candidate's stage."""


def registry_steps(registry_stage: str, target: str) -> list[str]:
    """The registry stages to record, in order, to bring it from ``registry_stage`` to ``target``.

    Raises:
        StageOutOfSyncError: the registry stage is retired, unknown, or past ``target``.
    """
    if registry_stage not in REGISTRY_ORDER:
        raise StageOutOfSyncError(f"the registry has this strategy at '{registry_stage}'")
    start, end = REGISTRY_ORDER.index(registry_stage), REGISTRY_ORDER.index(target)
    if start > end:
        raise StageOutOfSyncError(
            f"the registry has this strategy at '{registry_stage}', past promotion's '{target}'; "
            "a stage is recorded only through promotion-svc"
        )
    return list(REGISTRY_ORDER[start + 1 : end + 1])


def evidence_problems(
    strategy: dict[str, Any],
    job: dict[str, Any],
    trades: list[dict[str, Any]],
    *,
    used_job_ids: set[str],
) -> list[str]:
    """Why a backtest run is not evidence for ``strategy``; empty when it is."""
    job_id = str(job.get("job_id"))
    problems: list[str] = []
    if job.get("status") != "completed":
        problems.append(f"run {job_id} is not completed (status {job.get('status')})")
    if job.get("strategy_id") != strategy["strategy_id"]:
        problems.append(f"run {job_id} is of another strategy ({job.get('strategy_id')})")
    if job.get("is_research_override") or job.get("overrides"):
        problems.append(f"run {job_id} used parameter overrides; only the strategy's own parameters count")
    elif job.get("config_snapshot") != strategy.get("parameters"):
        problems.append(f"run {job_id} ran with other parameters than the strategy has now")
    if job.get("symbol") not in strategy.get("symbols", []):
        problems.append(f"run {job_id} is on {job.get('symbol')}, which the strategy does not trade")
    intervals = strategy.get("intervals") or []
    if intervals and job.get("interval") not in intervals:
        problems.append(f"run {job_id} is on {job.get('interval')}, not an interval the strategy trades")
    if job_id in used_job_ids:
        problems.append(f"run {job_id} is already the evidence for an earlier stage; run another window")
    if not problems and not trades:
        problems.append(f"run {job_id} closed no trades")
    return problems


def period_sharpe(trades: list[dict[str, Any]], *, initial_capital: float) -> float | None:
    """The gates' Sharpe for these trades, per period rather than annualized.

    The deflated Sharpe ratio compares a run with the cohort of runs tried for
    its family, all in the frequency of its own returns.
    """
    report = evaluate_trades(parse_trades(trades), initial_capital=initial_capital)
    if report.sharpe_ratio is None or not math.isfinite(report.sharpe_ratio):
        return None
    return report.sharpe_ratio / math.sqrt(_GATE_ANNUALIZATION)
