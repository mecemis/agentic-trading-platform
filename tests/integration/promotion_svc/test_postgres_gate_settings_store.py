"""Saved gate thresholds survive a fresh engine (real Postgres, migration 0007).

Run with ``pytest -m integration``. The test restores whatever an operator had
saved for the step before it ran.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from promotion_svc.gate_settings import PostgresGateSettingsStore
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

VALUES = {"min_trades": 7, "min_sharpe": 0.3, "max_drawdown_pct": 40.0}


def _db_url() -> str:
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    )


@pytest.fixture()
async def maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(_db_url())
    sm = async_sessionmaker(engine, expire_on_commit=False)
    store = PostgresGateSettingsStore(session_factory=sm)
    before = await store.get("backtested")
    yield sm
    if before:
        await store.put("backtested", before, by="itest-restore")
    else:
        await store.clear("backtested")
    await engine.dispose()


async def test_saved_values_survive_a_new_engine_and_clear_removes_them(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    await PostgresGateSettingsStore(session_factory=maker).put("backtested", VALUES, by="itest")

    engine = create_async_engine(_db_url())
    fresh = PostgresGateSettingsStore(session_factory=async_sessionmaker(engine, expire_on_commit=False))
    try:
        assert await fresh.get("backtested") == VALUES
        await fresh.put("backtested", {**VALUES, "min_trades": 9}, by="itest")
        assert (await fresh.get("backtested"))["min_trades"] == 9
        await fresh.clear("backtested")
        assert await fresh.get("backtested") == {}
    finally:
        await engine.dispose()
