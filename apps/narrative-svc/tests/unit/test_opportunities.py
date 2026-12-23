"""Opportunities output -- tokens grouped by risk tier, ranked by score."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.output import build_opportunities
from narrative_svc.scoring import RiskTier
from narrative_svc.scoring.scorer import TokenScoreSnapshot

_NOW = datetime(2026, 6, 17, tzinfo=UTC)


def _snap(tid: str, score: float, tier: RiskTier) -> TokenScoreSnapshot:
    return TokenScoreSnapshot(
        token_id=tid,
        symbol=tid.upper(),
        name=tid,
        market_cap=1e9,
        price=1.0,
        score=score,
        risk_tier=tier,
        features={"liquidity_ratio": 0.1},
        as_of=_NOW,
        evidence=[],
    )


@pytest.mark.unit
def test_opportunities_groups_by_tier_and_sorts_by_score() -> None:
    snaps = [
        _snap("a", 0.8, RiskTier.LOW),
        _snap("b", 0.9, RiskTier.HIGH),
        _snap("c", 0.5, RiskTier.LOW),
    ]

    out = build_opportunities(snaps, generated_at=_NOW)

    assert [t["id"] for t in out["tokens"]] == ["b", "a", "c"]  # global, score desc
    assert [t["id"] for t in out["by_risk_tier"]["low"]] == ["a", "c"]  # within tier, score desc
    assert out["by_risk_tier"]["high"][0]["id"] == "b"
    assert out["tokens"][0]["risk_tier"] == "high"
    assert out["generated_at"] == _NOW.isoformat()


@pytest.mark.unit
def test_opportunities_respects_top_n() -> None:
    snaps = [_snap(f"t{i}", i / 100, RiskTier.MEDIUM) for i in range(10)]

    out = build_opportunities(snaps, generated_at=_NOW, top_n=3)

    assert len(out["tokens"]) == 3
    assert out["tokens"][0]["id"] == "t9"  # highest score first


def test_opportunities_count_every_scored_token_not_just_the_shown_ones() -> None:
    snaps = [_snap(f"t{i}", 1 - i / 100, RiskTier.LOW if i < 4 else RiskTier.HIGH) for i in range(10)]

    out = build_opportunities(snaps, generated_at=_NOW, top_n=3)

    assert out["n_scored"] == 10
    assert out["tier_counts"] == {"low": 4, "medium": 0, "high": 6}
