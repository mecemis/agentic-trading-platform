"""Tests for promotion_svc.candidates — strategy candidate pipeline."""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import TradeRecord, evaluate_trades
from promotion_svc.candidates import (
    CandidateArtifact,
    CandidateLineage,
    StrategyCandidate,
    advance_candidate,
    create_candidate,
    evaluate_promotion,
    reject_candidate,
)

from platform_models.enums import PromotionStage

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _strong_evaluation():
    """Build an evaluation report that passes gates for every stage through APPROVED.

    Promotion thresholds tighten sharply as we approach LIVE — the APPROVED
    stage demands min_net_pnl=2500 and min_expectancy=50 (see
    ``evaluation_svc.metrics._gate_thresholds``). This fixture produces
    60 trades with 60% winners at +200 and 40% losers at -100, netting
    ~4680 PnL after fees and an expectancy of ~80 — enough to clear every
    promotion gate including APPROVED.
    """
    trades = [
        TradeRecord(
            symbol="BTCUSDT",
            direction="long",
            entry_price=100.0,
            exit_price=100.0 + (200.0 if i % 5 < 3 else -100.0),
            quantity=1.0,
            pnl=200.0 if i % 5 < 3 else -100.0,
            fee=2.0,
            slippage_bps=1.0,
            entry_at="2025-01-01T00:00:00Z",
            exit_at="2025-01-01T01:00:00Z",
            exit_reason="signal",
        )
        for i in range(60)
    ]
    # Cohort fixture so DSR is computable. The min_dsr gate fails
    # closed when DSR is None (López de Prado §14.7.3 — variance of
    # trial Sharpes is undefined for empty/singleton cohorts). Tight
    # cohort variance keeps DSR > 0.9 so the strategy passes all
    # stage thresholds, including approved (min_dsr=0.9).
    return evaluate_trades(trades, sr_trials_in_cohort=[0.10, 0.105, 0.11, 0.115, 0.12])


def _weak_evaluation():
    """Build an evaluation report that fails gates."""
    trades = [
        TradeRecord(
            symbol="BTCUSDT",
            direction="long",
            entry_price=100.0,
            exit_price=98.0,
            quantity=1.0,
            pnl=-2.0,
            fee=0.1,
            slippage_bps=1.0,
            entry_at="2025-01-01T00:00:00Z",
            exit_at="2025-01-01T01:00:00Z",
            exit_reason="stop_loss",
        )
        for _ in range(30)
    ]
    return evaluate_trades(trades)


def _lineage() -> CandidateLineage:
    return CandidateLineage(
        parent_strategy_id="example-momentum-v1",
        parent_candidate_id=None,
        origin="manual",
        mutation_description="Initial proposal",
    )


def _candidate(stage: str = PromotionStage.PROPOSED) -> StrategyCandidate:
    c = create_candidate(
        strategy_family="momentum",
        name="Momentum BTC v2",
        version="2.0.0",
        parameters={"rsi_upper": 70.0, "atr_multiplier": 1.5},
        symbols=["BTCUSDT"],
        lineage=_lineage(),
    )
    if stage != PromotionStage.PROPOSED:
        # Override stage for testing
        c = StrategyCandidate(
            candidate_id=c.candidate_id,
            strategy_family=c.strategy_family,
            name=c.name,
            version=c.version,
            parameters=c.parameters,
            parameter_bounds=c.parameter_bounds,
            symbols=c.symbols,
            lineage=c.lineage,
            current_stage=stage,
        )
    return c


# ---------------------------------------------------------------------------
# Create candidate
# ---------------------------------------------------------------------------


class TestCreateCandidate:
    def test_creates_in_proposed_stage(self) -> None:
        c = create_candidate(
            strategy_family="momentum",
            name="Test",
            version="1.0.0",
            parameters={},
            symbols=["BTCUSDT"],
            lineage=_lineage(),
        )
        assert c.current_stage == PromotionStage.PROPOSED
        assert c.is_active
        assert c.candidate_id

    def test_parameters_preserved(self) -> None:
        params = {"rsi_upper": 65.0, "atr_multiplier": 2.0}
        c = create_candidate(
            strategy_family="mean_reversion",
            name="MR v1",
            version="1.0.0",
            parameters=params,
            symbols=["ETHUSDT"],
            lineage=_lineage(),
        )
        assert c.parameters == params


# ---------------------------------------------------------------------------
# Evaluate promotion
# ---------------------------------------------------------------------------


class TestEvaluatePromotion:
    def test_strong_strategy_approved_for_backtested(self) -> None:
        c = _candidate(PromotionStage.PROPOSED)
        report = _strong_evaluation()
        decision = evaluate_promotion(c, report)
        assert decision.target_stage == PromotionStage.BACKTESTED
        assert decision.approved
        assert len(decision.blocking_gates) == 0

    def test_weak_strategy_blocked(self) -> None:
        c = _candidate(PromotionStage.PROPOSED)
        report = _weak_evaluation()
        decision = evaluate_promotion(c, report)
        assert not decision.approved
        assert len(decision.blocking_gates) > 0

    def test_approved_stage_requires_human_approval(self) -> None:
        c = _candidate(PromotionStage.SH_VALIDATED)
        report = _strong_evaluation()
        decision = evaluate_promotion(c, report)
        assert decision.target_stage == PromotionStage.APPROVED
        assert not decision.approved  # requires human
        assert decision.requires_human_approval

    def test_no_transition_from_live(self) -> None:
        c = _candidate(PromotionStage.LIVE)
        report = _strong_evaluation()
        decision = evaluate_promotion(c, report)
        assert not decision.approved
        assert "No forward transition" in decision.reason


# ---------------------------------------------------------------------------
# Advance / reject
# ---------------------------------------------------------------------------


class TestAdvanceReject:
    def test_advance_creates_new_snapshot(self) -> None:
        c = _candidate(PromotionStage.PROPOSED)
        report = _strong_evaluation()
        decision = evaluate_promotion(c, report)
        artifact = CandidateArtifact(
            artifact_id="art-1",
            artifact_type="backtest",
            stage="backtested",
            evaluation_report=report,
            gate_results=decision.gate_results,
        )
        advanced = advance_candidate(c, decision, artifact)
        assert advanced.current_stage == PromotionStage.BACKTESTED
        assert len(advanced.artifacts) == 1
        # Original unchanged (frozen)
        assert c.current_stage == PromotionStage.PROPOSED

    def test_advance_with_human_approval(self) -> None:
        c = _candidate(PromotionStage.SH_VALIDATED)
        report = _strong_evaluation()
        decision = evaluate_promotion(c, report)
        artifact = CandidateArtifact(
            artifact_id="art-2",
            artifact_type="shadow",
            stage="approved",
            evaluation_report=report,
            gate_results=decision.gate_results,
        )
        advanced = advance_candidate(
            c,
            decision,
            artifact,
            approved_by="operator@example.com",
            approved_at="2025-06-01T00:00:00Z",
        )
        assert advanced.current_stage == PromotionStage.APPROVED
        assert advanced.approved_by == "operator@example.com"

    def test_advance_without_approval_raises(self) -> None:
        c = _candidate(PromotionStage.PROPOSED)
        report = _weak_evaluation()
        decision = evaluate_promotion(c, report)
        artifact = CandidateArtifact(
            artifact_id="art-3",
            artifact_type="backtest",
            stage="backtested",
            evaluation_report=report,
            gate_results=decision.gate_results,
        )
        with pytest.raises(ValueError, match="Cannot advance"):
            advance_candidate(c, decision, artifact)

    def test_reject_retires_candidate(self) -> None:
        c = _candidate(PromotionStage.BACKTESTED)
        rejected = reject_candidate(c, "Failed walk-forward validation")
        assert rejected.current_stage == PromotionStage.RETIRED
        assert not rejected.is_active
        assert rejected.rejection_reason == "Failed walk-forward validation"
