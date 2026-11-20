"""NarrativeTracker -- turns stored observations into per-narrative snapshots."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.models import Observation
from narrative_svc.narrative.metrics import LifecycleStage
from narrative_svc.narrative.tracker import NarrativeTracker
from narrative_svc.store import InMemoryFeatureStore


def _obs(eid: str, metric: str, val: float, day: int) -> Observation:
    ts = datetime(2026, 1, day, tzinfo=UTC)
    return Observation(
        source="coingecko",
        entity_type="narrative",
        entity_id=eid,
        metric=metric,
        value=val,
        observed_at=ts,
        ingested_at=ts,
        meta={"name": eid.upper()},
    )


@pytest.mark.unit
async def test_snapshot_computes_strength_momentum_and_lifecycle() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("ai", "market_cap", v, d) for v, d in [(100, 1), (130, 2), (200, 3)]])
    await store.append([_obs("old", "market_cap", v, d) for v, d in [(500, 1), (450, 2), (400, 3)]])

    snaps = await NarrativeTracker(store).snapshot(now=datetime(2026, 1, 3, tzinfo=UTC))
    by = {s.narrative_id: s for s in snaps}

    assert by["ai"].lifecycle == LifecycleStage.ACCELERATING
    assert by["old"].lifecycle == LifecycleStage.EXHAUSTION
    assert by["old"].strength > by["ai"].strength  # old is bigger (mcap 400 vs 200)
    assert by["ai"].momentum > 0


@pytest.mark.unit
async def test_snapshot_falls_back_to_24h_change_without_history() -> None:
    # day 1: a single snapshot has no series, so momentum uses the 24h change field.
    store = InMemoryFeatureStore()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    await store.append([_obs("ai", "market_cap", 100.0, 1), _obs("ai", "market_cap_change_24h", 25.0, 1)])

    snaps = await NarrativeTracker(store).snapshot(now=now)

    assert snaps[0].momentum == pytest.approx(0.25)
    assert snaps[0].evidence  # references the observations used


@pytest.mark.unit
async def test_snapshot_respects_point_in_time_as_of() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("ai", "market_cap", v, d) for v, d in [(100, 1), (999, 5)]])

    snaps = await NarrativeTracker(store).snapshot(now=datetime(2026, 1, 2, tzinfo=UTC))

    assert snaps[0].market_cap == 100.0  # the Jan 5 value is in the future, excluded


@pytest.mark.unit
async def test_snapshot_includes_rolled_up_tvl() -> None:
    store = InMemoryFeatureStore()
    now = datetime(2026, 1, 3, tzinfo=UTC)
    await store.append(
        [
            _obs("ai", "market_cap", 200.0, 3),
            Observation(
                source="rollup",
                entity_type="narrative",
                entity_id="ai",
                metric="tvl",
                value=5_000_000.0,
                observed_at=now,
                ingested_at=now,
                meta={},
            ),
        ]
    )

    by = {s.narrative_id: s for s in await NarrativeTracker(store).snapshot(now=now)}

    assert by["ai"].tvl == 5_000_000.0
