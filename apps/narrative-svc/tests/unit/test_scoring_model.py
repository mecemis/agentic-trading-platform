"""Token scoring model -- risk tiers + composite score (pure, deterministic)."""

from __future__ import annotations

import pytest
from narrative_svc.scoring.model import (
    RiskTier,
    TokenFeatures,
    fdv_mcap_ratio,
    float_ratio,
    liquidity_ratio,
    risk_tier,
    token_score,
)


def _f(**kw: float | None) -> TokenFeatures:
    base: dict[str, float | None] = {
        "market_cap": 1_000_000_000.0,
        "volume_24h": 150_000_000.0,
        "price_change_24h": 0.05,
        "fdv": 1_100_000_000.0,
        "circulating_supply": 90.0,
        "total_supply": 100.0,
    }
    base.update(kw)
    return TokenFeatures(**base)  # type: ignore[arg-type]


@pytest.mark.unit
def test_liquidity_ratio() -> None:
    assert liquidity_ratio(_f(market_cap=1000, volume_24h=100)) == pytest.approx(0.1)


@pytest.mark.unit
def test_fdv_mcap_ratio_and_none() -> None:
    assert fdv_mcap_ratio(_f(market_cap=100, fdv=300)) == pytest.approx(3.0)
    assert fdv_mcap_ratio(_f(fdv=None)) is None


@pytest.mark.unit
def test_float_ratio() -> None:
    assert float_ratio(_f(circulating_supply=25, total_supply=100)) == pytest.approx(0.25)
    assert float_ratio(_f(total_supply=None)) is None


@pytest.mark.unit
def test_risk_tier_high_for_microcap() -> None:
    assert risk_tier(_f(market_cap=10_000_000)) == RiskTier.HIGH


@pytest.mark.unit
def test_risk_tier_high_for_illiquid() -> None:
    assert risk_tier(_f(volume_24h=1000)) == RiskTier.HIGH


@pytest.mark.unit
def test_risk_tier_high_for_heavy_dilution() -> None:
    assert risk_tier(_f(market_cap=1_000_000_000, fdv=4_000_000_000)) == RiskTier.HIGH


@pytest.mark.unit
def test_risk_tier_low_for_large_liquid_low_dilution() -> None:
    assert risk_tier(_f(market_cap=2_000_000_000, volume_24h=400_000_000, fdv=2_100_000_000)) == RiskTier.LOW


@pytest.mark.unit
def test_risk_tier_medium_otherwise() -> None:
    assert risk_tier(_f(market_cap=300_000_000, volume_24h=15_000_000, fdv=600_000_000)) == RiskTier.MEDIUM


@pytest.mark.unit
def test_token_score_bounded_and_monotonic_in_momentum() -> None:
    low = token_score(_f(price_change_24h=-0.10))
    high = token_score(_f(price_change_24h=0.15))
    assert 0.0 <= low <= 1.0
    assert 0.0 <= high <= 1.0
    assert high > low


@pytest.mark.unit
def test_token_score_strong_beats_weak() -> None:
    strong = token_score(
        _f(market_cap=5_000_000_000, volume_24h=1_000_000_000, price_change_24h=0.12, fdv=5_200_000_000)
    )
    weak = token_score(_f(market_cap=60_000_000, volume_24h=1_000_000, price_change_24h=-0.05, fdv=240_000_000))
    assert strong > weak
