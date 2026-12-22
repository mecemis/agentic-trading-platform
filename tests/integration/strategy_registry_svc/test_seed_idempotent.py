"""Seeding the example catalog twice adds each example once.

Requires Postgres with the ``strategies`` schema::

    uv run pytest -m integration tests/integration/strategy_registry_svc/
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from strategy_registry_svc.seed import _example, insert_missing

from platform_config import get_clock

pytestmark = pytest.mark.integration


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(database_url, pool_size=2, max_overflow=2)
    try:
        async with eng.connect() as conn:
            await conn.execute(text("SELECT 1 FROM strategies.strategies LIMIT 1"))
    except Exception as exc:  # pragma: no cover - skip path
        await eng.dispose()
        pytest.skip(f"strategies schema not reachable: {exc}")
    try:
        yield eng
    finally:
        await eng.dispose()


async def test_seeding_twice_adds_nothing_the_second_time(engine: AsyncEngine) -> None:
    prefix = f"itest-seed-{uuid.uuid4().hex[:8]}"
    now = get_clock().now()
    rows = [
        _example(now, strategy_id=f"{prefix}-a", name="a", family="momentum", description="d", symbol="BTC-USDT"),
        _example(now, strategy_id=f"{prefix}-b", name="b", family="tsmom", description="d", symbol="BTC-USDT"),
    ]
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with sessions() as session, session.begin():
            first = await insert_missing(session, rows)
        async with sessions() as session, session.begin():
            second = await insert_missing(session, rows)
        assert (first, second) == (2, 0)
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM strategies.strategies WHERE strategy_id LIKE :p"), {"p": f"{prefix}-%"}
            )
