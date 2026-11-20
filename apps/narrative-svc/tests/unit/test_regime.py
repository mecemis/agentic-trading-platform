"""Crypto-native macro regime -- risk-on/off from total mcap + BTC dominance +
stablecoin dry powder. Pure, point-in-time, degrades to neutral on thin data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from narrative_svc.models import Observation
from narrative_svc.narrative.regime import macro_regime
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 6, 21, tzinfo=UTC)
_THEN = _NOW - timedelta(days=30)


def _m(metric: str, value: float, when: datetime, entity: str = "crypto") -> Observation:
    return Observation(
        source="coingecko_global",
        entity_type="market",
        entity_id=entity,
        metric=metric,
        value=value,
        observed_at=when,
        ingested_at=when,
        meta={},
    )


async def _seed(
    store: InMemoryFeatureStore,
    *,
    mcap_then: float,
    mcap_now: float,
    dom_then: float,
    dom_now: float,
    stable_then: float,
    stable_now: float,
) -> None:
    await store.append(
        [
            _m("total_market_cap", mcap_then, _THEN),
            _m("total_market_cap", mcap_now, _NOW),
            _m("btc_dominance", dom_then, _THEN),
            _m("btc_dominance", dom_now, _NOW),
            _m("total_circulating_usd", stable_then, _THEN, entity="stablecoins"),
            _m("total_circulating_usd", stable_now, _NOW, entity="stablecoins"),
        ]
    )


@pytest.mark.unit
async def test_risk_on_when_mcap_up_dominance_down_stables_up() -> None:
    store = InMemoryFeatureStore()
    await _seed(
        store, mcap_then=2.0e12, mcap_now=2.3e12, dom_then=58.0, dom_now=56.0, stable_then=200e9, stable_now=220e9
    )

    r = await macro_regime(store, _NOW)

    assert r["risk_state"] == "risk_on"
    assert r["total_market_cap"] == 2.3e12
    assert r["btc_dominance"] == 56.0
    assert r["total_mcap_momentum"]["30d"] == pytest.approx(0.15)
    assert r["btc_dominance_change"]["30d"] == pytest.approx(-2.0)
    assert r["stablecoin"]["supply"] == 220e9


@pytest.mark.unit
async def test_risk_off_when_mcap_down_dominance_up_stables_down() -> None:
    store = InMemoryFeatureStore()
    await _seed(
        store, mcap_then=2.5e12, mcap_now=2.0e12, dom_then=54.0, dom_now=58.0, stable_then=230e9, stable_now=210e9
    )

    r = await macro_regime(store, _NOW)

    assert r["risk_state"] == "risk_off"


@pytest.mark.unit
async def test_empty_store_is_neutral() -> None:
    r = await macro_regime(InMemoryFeatureStore(), _NOW)
    assert r["risk_state"] == "neutral"
    assert r["total_market_cap"] is None
    assert r["btc_dominance"] is None
