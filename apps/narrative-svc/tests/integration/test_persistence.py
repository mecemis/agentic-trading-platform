"""End-to-end persistence: history compounds across separate runner/store runs.

This is the point of Slice 1.5 — once two daily cycles have run, momentum is
computed from PERSISTED multi-day history rather than the 24h-change fallback.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from narrative_svc.models import Observation
from narrative_svc.runner import IngestRunner
from narrative_svc.store.postgres import PostgresFeatureStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_DB_URL = os.environ.get(
    "NARRATIVE_TEST_DATABASE_URL",
    os.environ.get("DATABASE_URL")
    or os.environ.get("PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"),
)
_SRC = "_pgtest"


class _FakeAdapter:
    name = "fake"
    cost_tier = "free"

    def __init__(self, obs: list[Observation]) -> None:
        self._obs = obs

    async def fetch(self, now: datetime) -> list[Observation]:
        return self._obs


def _mcap(day: int, value: float) -> Observation:
    ts = datetime(2026, 4, day, tzinfo=UTC)
    return Observation(
        source=_SRC,
        entity_type="narrative",
        entity_id="pgtest-ai",
        metric="market_cap",
        value=value,
        observed_at=ts,
        ingested_at=ts,
        meta={"name": "AI"},
    )


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(_DB_URL)
    try:
        async with eng.connect() as conn:
            await conn.execute(text("SELECT 1 FROM narrative.observations LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        await eng.dispose()
        pytest.skip(f"narrative.observations not reachable (docker-up + migrate): {exc}")
    try:
        yield eng
    finally:
        async with eng.begin() as conn:
            await conn.execute(text("DELETE FROM narrative.observations WHERE source LIKE '_pgtest%'"))
        await eng.dispose()


@pytest.mark.integration
async def test_history_compounds_across_runner_instances(engine: AsyncEngine) -> None:
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    # Day 1 cycle — a fresh runner+store, as a cron run would build.
    await IngestRunner(PostgresFeatureStore(sessionmaker), [_FakeAdapter([_mcap(1, 100.0)])]).ingest(
        datetime(2026, 4, 1, tzinfo=UTC)
    )
    # Day 2 cycle — a SEPARATE runner+store instance (next day's cron).
    radar = await IngestRunner(PostgresFeatureStore(sessionmaker), [_FakeAdapter([_mcap(2, 150.0)])]).run_once(
        datetime(2026, 4, 2, tzinfo=UTC)
    )

    # A third, fresh store reads BOTH days back from Postgres.
    history = await PostgresFeatureStore(sessionmaker).history("narrative", "pgtest-ai", "market_cap")
    assert [o.value for o in history] == [100.0, 150.0]

    # Momentum now comes from persisted history (150/100 - 1), not the 24h fallback.
    ai = next(n for n in radar["narratives"] if n["id"] == "pgtest-ai")
    assert ai["momentum"] == pytest.approx(0.5)
