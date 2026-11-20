"""Paper portfolio construction -- suggested thematic spot portfolios.

Pure, deterministic: core (BTC/ETH) + risk-tier-filtered, score-weighted, capped
satellites. Advisory only (no execution).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.portfolio.builder import build_portfolio, build_portfolios
from narrative_svc.portfolio.templates import AGGRESSIVE, BALANCED, CONSERVATIVE
from narrative_svc.scoring.model import RiskTier
from narrative_svc.scoring.scorer import TokenScoreSnapshot

_NOW = datetime(2026, 6, 18, tzinfo=UTC)


def _cand(tid: str, score: float, tier: RiskTier, unlock_risk: float = 0.0) -> TokenScoreSnapshot:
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
        unlock_risk=unlock_risk,
    )


@pytest.mark.unit
def test_conservative_has_core_and_only_low_risk_satellites() -> None:
    cands = [
        _cand("uniswap", 0.7, RiskTier.LOW),
        _cand("aave", 0.6, RiskTier.LOW),
        _cand("pepe", 0.9, RiskTier.HIGH),  # high risk -> excluded from conservative
        _cand("solana", 0.5, RiskTier.MEDIUM),  # medium -> excluded from conservative
    ]

    p = build_portfolio(cands, CONSERVATIVE, _NOW)

    core = {pos.token_id for pos in p.positions if pos.kind == "core"}
    sats = [pos for pos in p.positions if pos.kind == "satellite"]
    assert core == {"bitcoin", "ethereum"}
    assert {s.token_id for s in sats} == {"uniswap", "aave"}
    assert all(s.risk_tier == "low" for s in sats)
    assert sum(pos.weight for pos in p.positions) <= 1.0 + 1e-9


@pytest.mark.unit
def test_per_token_cap_respected() -> None:
    cands = [_cand("uniswap", 0.99, RiskTier.LOW), _cand("aave", 0.01, RiskTier.LOW)]

    p = build_portfolio(cands, CONSERVATIVE, _NOW)

    for s in (pos for pos in p.positions if pos.kind == "satellite"):
        assert s.weight <= CONSERVATIVE.max_weight_per_token + 1e-9


@pytest.mark.unit
def test_higher_score_satellite_gets_at_least_as_much_weight() -> None:
    cands = [_cand("hi", 0.8, RiskTier.MEDIUM), _cand("lo", 0.4, RiskTier.MEDIUM)]

    p = build_portfolio(cands, BALANCED, _NOW)
    w = {pos.token_id: pos.weight for pos in p.positions if pos.kind == "satellite"}

    assert w["hi"] >= w["lo"]


@pytest.mark.unit
def test_aggressive_allows_high_risk_and_caps_position_count() -> None:
    tiers = [RiskTier.LOW, RiskTier.MEDIUM, RiskTier.HIGH]
    cands = [_cand(f"t{i}", 0.5 + i * 0.01, tiers[i % 3]) for i in range(30)]

    p = build_portfolio(cands, AGGRESSIVE, _NOW)
    sats = [pos for pos in p.positions if pos.kind == "satellite"]

    assert len(sats) == AGGRESSIVE.max_positions
    assert any(s.risk_tier == "high" for s in sats)


@pytest.mark.unit
def test_severe_unlock_excluded_despite_high_score() -> None:
    cands = [
        _cand("clean", 0.5, RiskTier.MEDIUM, unlock_risk=0.1),
        _cand("cliff", 0.95, RiskTier.MEDIUM, unlock_risk=0.8),  # severe overhang
    ]

    p = build_portfolio(cands, BALANCED, _NOW)
    sats = {pos.token_id for pos in p.positions if pos.kind == "satellite"}

    assert "clean" in sats
    assert "cliff" not in sats  # excluded by severe unlock risk even though it scores higher


@pytest.mark.unit
def test_unlock_risk_haircuts_weight() -> None:
    # Equal raw scores; "b" carries elevated (not severe) unlock risk. Spread across
    # enough names that the per-token cap doesn't bind, so the haircut is visible.
    fillers = [_cand(f"f{i}", 0.6, RiskTier.MEDIUM) for i in range(10)]
    cands = [
        _cand("a", 0.6, RiskTier.MEDIUM, unlock_risk=0.0),
        _cand("b", 0.6, RiskTier.MEDIUM, unlock_risk=0.5),
        *fillers,
    ]

    p = build_portfolio(cands, BALANCED, _NOW)
    w = {pos.token_id: pos.weight for pos in p.positions if pos.kind == "satellite"}

    assert "b" in w  # elevated (not severe) -> still held, just lighter
    assert w["a"] > w["b"]


@pytest.mark.unit
def test_build_portfolios_returns_all_three() -> None:
    ports = build_portfolios([_cand("uniswap", 0.7, RiskTier.LOW)], _NOW)

    assert set(ports.keys()) == {"conservative", "balanced", "aggressive"}
    assert all(any(pos.kind == "core" for pos in p.positions) for p in ports.values())
