"""An AI job's pick survives a fresh engine, and the table refuses bad rows (real Postgres, migration 0008).

Run with ``pytest -m integration``. The test restores whatever an operator had
saved for the job before it ran; the running service reads the table only at
startup, so the brief change never reaches it.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from llm_research_svc.task_llm import PostgresTaskStore, TaskChoice
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

TASK = "strategy_draft"


def _db_url() -> str:
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    )


@pytest.fixture()
async def maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(_db_url())
    sm = async_sessionmaker(engine, expire_on_commit=False)
    store = PostgresTaskStore(sm)
    before = (await store.list()).get(TASK)
    yield sm
    if before is not None:
        await store.put(TASK, before)
    else:
        await store.clear(TASK)
    await engine.dispose()


async def test_a_pick_survives_a_new_engine_and_clear_removes_it(maker: async_sessionmaker[AsyncSession]) -> None:
    await PostgresTaskStore(maker).put(TASK, TaskChoice(backend="ollama", model="itest-model"))

    engine = create_async_engine(_db_url())
    fresh = PostgresTaskStore(async_sessionmaker(engine, expire_on_commit=False))
    try:
        assert (await fresh.list())[TASK] == TaskChoice(backend="ollama", model="itest-model")
        await fresh.put(TASK, TaskChoice(backend="ollama", model="itest-model-2"))
        assert (await fresh.list())[TASK].model == "itest-model-2"
        await fresh.clear(TASK)
        assert TASK not in await fresh.list()
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("task", "backend"),
    [("trading", "ollama"), (TASK, "Bad Name"), (TASK, "x")],
)
async def test_the_table_refuses_an_unknown_job_or_a_malformed_source(
    maker: async_sessionmaker[AsyncSession], task: str, backend: str
) -> None:
    async with maker() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text("INSERT INTO research.task_llm (task, backend, model) VALUES (:t, :b, 'm')"),
                {"t": task, "b": backend},
            )
        await session.rollback()
