"""PostgresSnapshotStore -- same latest-wins contract as the in-memory store,
exercised against a real Postgres (narrative.dashboard_snapshots, migration 0025).

Skips cleanly if the table is not reachable (run `make docker-up && make
migrate`). Isolates itself with ``_pgtest`` view-key prefixes and cleans up.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from narrative_svc.store.snapshots import PostgresSnapshotStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_DB_URL = os.environ.get(
    "NARRATIVE_TEST_DATABASE_URL",
    os.environ.get("DATABASE_URL")
    or os.environ.get("PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"),
)
_VIEW = "_pgtest_radar"
_T1 = datetime(2026, 6, 17, tzinfo=UTC)
_T2 = datetime(2026, 6, 18, tzinfo=UTC)


@pytest_asyncio.fixture
async def store() -> AsyncIterator[PostgresSnapshotStore]:
    engine = create_async_engine(_DB_URL)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM narrative.dashboard_snapshots LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"narrative.dashboard_snapshots not reachable (docker-up + migrate): {exc}")
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield PostgresSnapshotStore(sessionmaker)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM narrative.dashboard_snapshots WHERE view_key LIKE '_pgtest%'"))
        await engine.dispose()


@pytest.mark.integration
async def test_latest_returns_none_when_absent(store: PostgresSnapshotStore) -> None:
    assert await store.latest(_VIEW) is None


@pytest.mark.integration
async def test_put_then_latest_round_trips_jsonb(store: PostgresSnapshotStore) -> None:
    payload = {"generated_at": _T1.isoformat(), "narratives": [{"id": "ai", "strength": 0.9}]}

    await store.put(_VIEW, _T1, payload)
    snap = await store.latest(_VIEW)

    assert snap is not None
    assert snap.view_key == _VIEW
    assert snap.generated_at == _T1
    assert snap.payload == payload  # JSONB round-trips


@pytest.mark.integration
async def test_latest_supersedes_older_generated_at(store: PostgresSnapshotStore) -> None:
    await store.put(_VIEW, _T1, {"day": 1})
    await store.put(_VIEW, _T2, {"day": 2})

    snap = await store.latest(_VIEW)

    assert snap is not None
    assert snap.generated_at == _T2
    assert snap.payload == {"day": 2}


@pytest.mark.integration
async def test_put_is_idempotent_on_view_and_time(store: PostgresSnapshotStore) -> None:
    await store.put(_VIEW, _T1, {"v": 1})
    await store.put(_VIEW, _T1, {"v": 2})  # same (view_key, generated_at) -> overwrite

    snap = await store.latest(_VIEW)
    assert snap is not None and snap.payload == {"v": 2}
