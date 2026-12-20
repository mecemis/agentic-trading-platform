"""research.llm_sources against a real Postgres (migration 0004).

Skips if the table is not reachable. Uses ``pgtest-`` names and removes them.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from llm_research_svc.sources import PostgresSourceStore
from platform_llm.custom_sources import CustomSource
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_DB_URL = os.environ.get(
    "LLM_RESEARCH_TEST_DATABASE_URL",
    os.environ.get("DATABASE_URL")
    or os.environ.get("PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"),
)


@pytest_asyncio.fixture
async def sessionmaker_fx() -> AsyncIterator[async_sessionmaker]:
    engine = create_async_engine(_DB_URL)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM research.llm_sources LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"research.llm_sources not reachable (alembic upgrade head): {exc}")
    sm = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield sm
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM research.llm_sources WHERE name LIKE 'pgtest-%'"))
        await engine.dispose()


def _source(**over: object) -> CustomSource:
    fields: dict[str, object] = {"name": "pgtest-a", "base_url": "http://localhost:9/v1", "models": ["m1", "m2"]}
    fields.update(over)
    return CustomSource.model_validate(fields)


async def _mine(store: PostgresSourceStore) -> list[CustomSource]:
    return [s for s in await store.list() if s.name.startswith("pgtest-")]


async def test_a_source_round_trips_and_an_upsert_replaces_it(sessionmaker_fx: async_sessionmaker) -> None:
    store = PostgresSourceStore(sessionmaker_fx)

    await store.upsert(_source())
    await store.upsert(_source(models=["m3"], structured_output="prompt"))

    assert await _mine(store) == [_source(models=["m3"], structured_output="prompt")]


async def test_delete_reports_whether_a_row_went(sessionmaker_fx: async_sessionmaker) -> None:
    store = PostgresSourceStore(sessionmaker_fx)
    await store.upsert(_source())

    assert await store.delete("pgtest-a") is True
    assert await store.delete("pgtest-a") is False
    assert await _mine(store) == []


async def test_the_table_refuses_a_url_with_credentials_even_when_written_by_hand(
    sessionmaker_fx: async_sessionmaker,
) -> None:
    async with sessionmaker_fx() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO research.llm_sources (name, base_url, models) "
                    "VALUES ('pgtest-b', 'https://u:p@example.com/v1', '[\"m\"]')"
                )
            )
