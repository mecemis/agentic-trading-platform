"""PostgresFeatureStore -- same point-in-time contract as the in-memory store,
exercised against a real Postgres (narrative.observations from migration 0024).

Skips cleanly if the DB/table is not reachable (run `make docker-up && make
migrate`). Isolates itself with a ``_pgtest`` source + ``pgtest-`` entity ids and
cleans up after each test.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from narrative_svc.models import Observation
from narrative_svc.store.postgres import PostgresFeatureStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_DB_URL = os.environ.get(
    "NARRATIVE_TEST_DATABASE_URL",
    os.environ.get("DATABASE_URL")
    or os.environ.get("PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"),
)
_SRC = "_pgtest"


def _obs(eid: str, metric: str, value: float, day: int) -> Observation:
    ts = datetime(2026, 3, day, tzinfo=UTC)
    return Observation(
        source=_SRC,
        entity_type="narrative",
        entity_id=f"pgtest-{eid}",
        metric=metric,
        value=value,
        observed_at=ts,
        ingested_at=ts,
        meta={"name": eid},
    )


@pytest_asyncio.fixture
async def store() -> AsyncIterator[PostgresFeatureStore]:
    engine = create_async_engine(_DB_URL)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM narrative.observations LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"narrative.observations not reachable (docker-up + migrate): {exc}")
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield PostgresFeatureStore(sessionmaker)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM narrative.observations WHERE source LIKE '_pgtest%'"))
        await engine.dispose()


@pytest.mark.integration
async def test_latest_and_point_in_time_as_of(store: PostgresFeatureStore) -> None:
    await store.append([_obs("ai", "market_cap", 100.0, 1), _obs("ai", "market_cap", 150.0, 2)])

    latest = await store.latest("narrative", "pgtest-ai", "market_cap")
    as_of = await store.latest("narrative", "pgtest-ai", "market_cap", as_of=datetime(2026, 3, 1, 12, tzinfo=UTC))

    assert latest is not None and latest.value == 150.0
    assert as_of is not None and as_of.value == 100.0
    assert latest.meta["name"] == "ai"  # JSONB round-trips


@pytest.mark.integration
async def test_append_is_idempotent_on_natural_key(store: PostgresFeatureStore) -> None:
    obs = _obs("ai", "market_cap", 100.0, 1)
    first = await store.append([obs])
    second = await store.append([obs])

    assert first == 1
    assert second == 0
    assert len(await store.history("narrative", "pgtest-ai", "market_cap")) == 1


@pytest.mark.integration
async def test_history_ordered_and_entities(store: PostgresFeatureStore) -> None:
    await store.append([_obs("ai", "market_cap", 150.0, 2), _obs("ai", "market_cap", 100.0, 1)])
    await store.append([_obs("depin", "market_cap", 50.0, 1)])

    hist = await store.history("narrative", "pgtest-ai", "market_cap")
    ids = await store.entities("narrative")

    assert [o.value for o in hist] == [100.0, 150.0]
    assert "pgtest-ai" in ids and "pgtest-depin" in ids


@pytest.mark.integration
async def test_append_large_batch_chunks_under_param_limit(store: PostgresFeatureStore) -> None:
    # 5000 rows x 8 cols = 40000 bind params > asyncpg's 32767 limit; append must
    # chunk. (Reproduces the live DeFiLlama failure: 11928 protocols silently lost.)
    ts = datetime(2026, 3, 9, tzinfo=UTC)
    big = [
        Observation(
            source=_SRC,
            entity_type="narrative",
            entity_id=f"pgtest-bulk-{i}",
            metric="market_cap",
            value=float(i),
            observed_at=ts,
            ingested_at=ts,
            meta={},
        )
        for i in range(5000)
    ]

    inserted = await store.append(big)

    assert inserted == 5000
    assert (await store.latest("narrative", "pgtest-bulk-4999", "market_cap")).value == 4999.0  # type: ignore[union-attr]
