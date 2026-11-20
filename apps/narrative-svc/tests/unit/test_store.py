"""Point-in-time feature store -- the spine of the narrative module.

The store is append-only and bitemporal: every observation carries when the
world produced it (observed_at) and when we recorded it (ingested_at). Reads
answer "latest value as of time T" so downstream computation and any future
backtest cannot see the future.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.models import Observation
from narrative_svc.store import InMemoryFeatureStore


def _obs(entity_id: str, metric: str, value: float, day: int) -> Observation:
    ts = datetime(2026, 1, day, tzinfo=UTC)
    return Observation(
        source="coingecko",
        entity_type="narrative",
        entity_id=entity_id,
        metric=metric,
        value=value,
        observed_at=ts,
        ingested_at=ts,
    )


@pytest.mark.unit
async def test_latest_returns_most_recent_observation() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("ai-agents", "market_cap", 100.0, 1), _obs("ai-agents", "market_cap", 150.0, 2)])

    latest = await store.latest("narrative", "ai-agents", "market_cap")

    assert latest is not None
    assert latest.value == 150.0


@pytest.mark.unit
async def test_latest_as_of_excludes_future_observations() -> None:
    # point-in-time correctness: as-of Jan 1 noon must NOT see the Jan 2 value.
    store = InMemoryFeatureStore()
    await store.append([_obs("ai-agents", "market_cap", 100.0, 1), _obs("ai-agents", "market_cap", 150.0, 2)])

    latest = await store.latest(
        "narrative",
        "ai-agents",
        "market_cap",
        as_of=datetime(2026, 1, 1, 12, tzinfo=UTC),
    )

    assert latest is not None
    assert latest.value == 100.0


@pytest.mark.unit
async def test_latest_missing_returns_none() -> None:
    store = InMemoryFeatureStore()
    assert await store.latest("narrative", "nope", "market_cap") is None


@pytest.mark.unit
async def test_history_returns_chronological_series() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("ai-agents", "market_cap", 150.0, 2), _obs("ai-agents", "market_cap", 100.0, 1)])

    hist = await store.history("narrative", "ai-agents", "market_cap")

    assert [o.value for o in hist] == [100.0, 150.0]


@pytest.mark.unit
async def test_append_is_idempotent_on_natural_key() -> None:
    # re-ingesting the identical snapshot must not duplicate the row.
    store = InMemoryFeatureStore()
    obs = _obs("ai-agents", "market_cap", 100.0, 1)
    await store.append([obs])
    await store.append([obs])

    hist = await store.history("narrative", "ai-agents", "market_cap")

    assert len(hist) == 1


@pytest.mark.unit
async def test_entities_lists_distinct_ids_for_type() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("ai-agents", "market_cap", 100.0, 1), _obs("depin", "market_cap", 50.0, 1)])

    ids = await store.entities("narrative")

    assert set(ids) == {"ai-agents", "depin"}
