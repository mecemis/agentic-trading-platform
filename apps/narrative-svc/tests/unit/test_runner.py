"""IngestRunner -- orchestrates adapters -> store -> tracker -> radar."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.models import Observation
from narrative_svc.runner import IngestRunner
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 1, 1, tzinfo=UTC)


class _FakeAdapter:
    name = "fake"
    cost_tier = "free"

    def __init__(self, obs: list[Observation]) -> None:
        self._obs = obs

    async def fetch(self, now: datetime) -> list[Observation]:
        return self._obs


class _BrokenAdapter:
    name = "broken"
    cost_tier = "free"

    async def fetch(self, now: datetime) -> list[Observation]:
        raise RuntimeError("boom")


def _obs(metric: str, value: float) -> Observation:
    return Observation(
        source="fake",
        entity_type="narrative",
        entity_id="ai",
        metric=metric,
        value=value,
        observed_at=_NOW,
        ingested_at=_NOW,
        meta={"name": "AI"},
    )


@pytest.mark.unit
async def test_run_once_ingests_and_returns_radar() -> None:
    store = InMemoryFeatureStore()
    runner = IngestRunner(store, [_FakeAdapter([_obs("market_cap", 100.0), _obs("market_cap_change_24h", 20.0)])])

    radar = await runner.run_once(now=_NOW)

    assert radar["narratives"][0]["id"] == "ai"
    assert radar["narratives"][0]["momentum"] == pytest.approx(0.2)


@pytest.mark.unit
async def test_run_once_is_idempotent_across_cycles() -> None:
    store = InMemoryFeatureStore()
    runner = IngestRunner(store, [_FakeAdapter([_obs("market_cap", 100.0)])])

    await runner.run_once(now=_NOW)
    await runner.run_once(now=_NOW)

    assert len(await store.history("narrative", "ai", "market_cap")) == 1


@pytest.mark.unit
async def test_ingest_is_fail_soft_per_adapter() -> None:
    # a broken source must not sink the cycle; the good source still lands.
    store = InMemoryFeatureStore()
    runner = IngestRunner(store, [_BrokenAdapter(), _FakeAdapter([_obs("market_cap", 100.0)])])

    new_rows = await runner.ingest(now=_NOW)

    assert new_rows == 1
    assert await store.latest("narrative", "ai", "market_cap") is not None
