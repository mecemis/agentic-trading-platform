"""Capital-flow / sector-rotation metrics.

Rotation is inherently *relative*: a narrative's share of total market cap / TVL /
volume rising means capital is rotating into it, independent of the market-wide
move (the broad price change cancels in the share). Pure, deterministic, testable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from narrative_svc.models import Observation
from narrative_svc.narrative.flows import narrative_flows, share, stablecoin_regime
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 6, 19, tzinfo=UTC)
_THEN = _NOW - timedelta(days=30)


def _ob(entity_id: str, metric: str, value: float, when: datetime, *, etype: str = "narrative") -> Observation:
    return Observation(
        source="test",
        entity_type=etype,
        entity_id=entity_id,
        metric=metric,
        value=value,
        observed_at=when,
        ingested_at=when,
        meta={},
    )


@pytest.mark.unit
def test_share_handles_zero_total() -> None:
    assert share(10.0, 40.0) == 0.25
    assert share(10.0, 0.0) == 0.0


@pytest.mark.unit
async def test_narrative_flows_ranks_rotation() -> None:
    store = InMemoryFeatureStore()
    # alpha gains share, gamma loses share, beta flat-in-absolute (loses share as total grows).
    await store.append(
        [
            _ob("alpha", "market_cap", 100.0, _THEN),
            _ob("beta", "market_cap", 100.0, _THEN),
            _ob("gamma", "market_cap", 100.0, _THEN),
            _ob("alpha", "market_cap", 300.0, _NOW),
            _ob("beta", "market_cap", 100.0, _NOW),
            _ob("gamma", "market_cap", 50.0, _NOW),
        ]
    )

    flows = {f.narrative_id: f for f in await narrative_flows(store, _NOW, window_days=30)}

    # Share rotation: alpha in, gamma out.
    assert flows["alpha"].mcap_share_change > 0 > flows["gamma"].mcap_share_change
    assert flows["alpha"].rotation_score > flows["beta"].rotation_score > flows["gamma"].rotation_score
    # Approx dollars rotated (share change * current total), sign-correct.
    assert flows["alpha"].mcap_flow_usd > 0 > flows["gamma"].mcap_flow_usd
    assert flows["alpha"].direction == "inflow"
    assert flows["gamma"].direction == "outflow"


@pytest.mark.unit
async def test_narrative_flows_uses_earliest_when_window_exceeds_history() -> None:
    store = InMemoryFeatureStore()
    # Only 5 days of history but a 30d window -> use the earliest point in-window,
    # not give up and report neutral (the signal should work before 30d accrues).
    five_d = _NOW - timedelta(days=5)
    await store.append(
        [
            _ob("alpha", "market_cap", 100.0, five_d),
            _ob("beta", "market_cap", 100.0, five_d),
            _ob("alpha", "market_cap", 200.0, _NOW),
            _ob("beta", "market_cap", 100.0, _NOW),
        ]
    )

    flows = {f.narrative_id: f for f in await narrative_flows(store, _NOW, window_days=30)}

    assert flows["alpha"].mcap_share_change > 0 > flows["beta"].mcap_share_change
    assert flows["alpha"].direction == "inflow"
    assert flows["beta"].direction == "outflow"


@pytest.mark.unit
async def test_narrative_flows_neutral_when_no_history() -> None:
    store = InMemoryFeatureStore()
    # Only a "now" point — no prior to diff against → neutral, not a crash.
    await store.append([_ob("solo", "market_cap", 100.0, _NOW)])

    flows = await narrative_flows(store, _NOW, window_days=30)

    assert len(flows) == 1
    assert flows[0].mcap_share_change == 0.0
    assert flows[0].direction == "neutral"


@pytest.mark.unit
async def test_stablecoin_regime_momentum_and_direction() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _ob("stablecoins", "total_circulating_usd", 200e9, _NOW - timedelta(days=30), etype="market"),
            _ob("stablecoins", "total_circulating_usd", 210e9, _NOW - timedelta(days=7), etype="market"),
            _ob("stablecoins", "total_circulating_usd", 220e9, _NOW, etype="market"),
        ]
    )

    regime = await stablecoin_regime(store, _NOW, windows=(7, 30))

    assert regime["supply"] == 220e9
    assert regime["momentum"]["30d"] == pytest.approx(0.10, abs=1e-6)
    assert regime["momentum"]["7d"] == pytest.approx(220 / 210 - 1, abs=1e-6)
    assert regime["direction"] == "expanding"


@pytest.mark.unit
async def test_stablecoin_regime_empty_store() -> None:
    regime = await stablecoin_regime(InMemoryFeatureStore(), _NOW)
    assert regime["supply"] is None
    assert regime["direction"] == "flat"
