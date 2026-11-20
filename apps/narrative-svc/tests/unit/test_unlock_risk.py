"""Unlock-risk feature -- supply-overhang magnitude (FDV/MC + float) plus an
optional imminent-unlock event (timing). Pure and deterministic.

Magnitude works today from data we already ingest; the timing path is exercised
here with a synthetic event so the CoinMarketCal adapter can slot in unchanged.
"""

from __future__ import annotations

import pytest
from narrative_svc.scoring.model import TokenFeatures, UnlockEvent, unlock_risk, unlock_severity


def _f(**kw: float | None) -> TokenFeatures:
    base: dict[str, float | None] = {
        "market_cap": 1_000_000_000.0,
        "volume_24h": 150_000_000.0,
        "price_change_24h": 0.0,
        "fdv": 1_050_000_000.0,  # FDV/MC ~1.05 -> low overhang
        "circulating_supply": 95.0,
        "total_supply": 100.0,  # 95% float -> low overhang
    }
    base.update(kw)
    return TokenFeatures(**base)  # type: ignore[arg-type]


@pytest.mark.unit
def test_unlock_risk_low_for_high_float_low_fdv() -> None:
    assert unlock_risk(_f()) < 0.2


@pytest.mark.unit
def test_unlock_risk_high_from_fdv_overhang() -> None:
    # FDV/MC = 4 -> almost all supply still to unlock.
    assert unlock_risk(_f(market_cap=1_000_000_000, fdv=4_000_000_000)) >= 0.66


@pytest.mark.unit
def test_unlock_risk_high_from_low_float_even_without_fdv() -> None:
    # 20% circulating, FDV unknown -> float alone must flag the overhang.
    r = unlock_risk(_f(fdv=None, circulating_supply=20.0, total_supply=100.0))
    assert r >= 0.66


@pytest.mark.unit
def test_unlock_risk_unknown_is_zero() -> None:
    assert unlock_risk(_f(fdv=None, circulating_supply=None, total_supply=None)) == 0.0


@pytest.mark.unit
def test_imminent_unlock_event_dominates_clean_token() -> None:
    clean = _f()  # magnitude ~0
    assert unlock_risk(clean) < 0.2
    # a large unlock in 3 days must override the benign magnitude
    soon = unlock_risk(clean, unlock_event=UnlockEvent(days_until=3, pct_of_float=0.08))
    assert soon >= 0.66


@pytest.mark.unit
def test_distant_unlock_event_ignored() -> None:
    clean = _f()
    far = unlock_risk(clean, unlock_event=UnlockEvent(days_until=180, pct_of_float=0.08))
    assert far == unlock_risk(clean)  # beyond horizon -> magnitude only


@pytest.mark.unit
def test_unlock_severity_bands() -> None:
    assert unlock_severity(0.1) == "low"
    assert unlock_severity(0.5) == "elevated"
    assert unlock_severity(0.8) == "severe"
