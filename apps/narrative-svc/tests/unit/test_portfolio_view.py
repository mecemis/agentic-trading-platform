"""Portfolio view -- dashboard-ready JSON for the three suggested portfolios."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.output import build_portfolios_view
from narrative_svc.portfolio import build_portfolios
from narrative_svc.scoring.model import RiskTier
from narrative_svc.scoring.scorer import TokenScoreSnapshot

_NOW = datetime(2026, 6, 18, tzinfo=UTC)


def _cand(tid: str, score: float, tier: RiskTier) -> TokenScoreSnapshot:
    return TokenScoreSnapshot(
        token_id=tid,
        symbol=tid.upper(),
        name=tid,
        market_cap=1e9,
        price=1.0,
        score=score,
        risk_tier=tier,
        features={},
        as_of=_NOW,
        evidence=[],
    )


@pytest.mark.unit
def test_build_portfolios_view_serializes_all_three() -> None:
    view = build_portfolios_view(build_portfolios([_cand("uniswap", 0.7, RiskTier.LOW)], _NOW), generated_at=_NOW)

    assert view["generated_at"] == _NOW.isoformat()
    assert set(view["portfolios"]) == {"conservative", "balanced", "aggressive"}

    cons = view["portfolios"]["conservative"]
    assert cons["template"] == "conservative"
    assert any(p["kind"] == "core" for p in cons["positions"])
    assert 0.0 <= cons["invested"] <= 1.0 + 1e-9
