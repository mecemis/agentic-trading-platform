"""The runner's Postgres state: a (strategy, bar) is decided once, and barriers round-trip.

Requires Postgres with migrations 0005 and 0006 (``strategy_runner`` schema)::

    make migrate
    uv run pytest -m integration tests/integration/strategy_runner_svc/
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from strategy_runner_svc.decision import Decision
from strategy_runner_svc.store import Barriers, ManualClose, PostgresRunnerStore

pytestmark = pytest.mark.integration

_PREFIX = "itest-runner-"
BAR = datetime(2026, 12, 22, 9, tzinfo=UTC)


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(database_url, pool_size=2, max_overflow=2)
    try:
        async with eng.connect() as conn:
            found = await conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = 'strategy_runner'")
            )
            if found.first() is None:
                pytest.skip("strategy_runner schema missing; run `make migrate`")
    except Exception as exc:  # pragma: no cover - skip path
        await eng.dispose()
        pytest.skip(f"Postgres not reachable: {exc}")
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest.fixture()
async def store(engine: AsyncEngine) -> AsyncIterator[PostgresRunnerStore]:
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def clean() -> None:
        async with sessions() as s:
            for table in ("decisions", "barriers", "manual_closes"):
                await s.execute(
                    text(f"DELETE FROM strategy_runner.{table} WHERE strategy_id LIKE :p"), {"p": _PREFIX + "%"}
                )
            await s.commit()

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        async with sessions() as s:
            yield s

    factory: Callable[[], AbstractAsyncContextManager[AsyncSession]] = session
    await clean()
    yield PostgresRunnerStore(factory)
    await clean()


async def test_a_bar_is_claimed_once(store: PostgresRunnerStore) -> None:
    decision = Decision(action="open", direction="long", reason="momentum long")
    assert await store.claim(_PREFIX + "a", BAR, decision) is True
    assert await store.claim(_PREFIX + "a", BAR, decision) is False
    await store.finish(_PREFIX + "a", BAR, intent_id="i-1", verdict="approved", detail=None)

    [row] = await store.recent(_PREFIX + "a", 10)
    assert (row.action, row.direction, row.intent_id, row.verdict) == ("open", "long", "i-1", "approved")
    assert row.bar_open_time == BAR


async def test_barriers_round_trip_and_clear(store: PostgresRunnerStore) -> None:
    sid = _PREFIX + "b"
    await store.set_barriers(sid, Barriers("long", stop_loss=95.5, take_profit=None))
    assert await store.barriers(sid) == Barriers("long", stop_loss=95.5, take_profit=None)
    await store.set_barriers(sid, Barriers("short", stop_loss=110.0, take_profit=90.0))
    assert await store.barriers(sid) == Barriers("short", stop_loss=110.0, take_profit=90.0)
    assert sid in await store.held_strategy_ids()
    await store.set_barriers(sid, None)
    assert await store.barriers(sid) is None
    assert sid not in await store.held_strategy_ids()


async def test_manual_close_claim_is_idempotent(store: PostgresRunnerStore) -> None:
    record = ManualClose(
        intent_id=_PREFIX + "manual-1",
        strategy_id=_PREFIX + "m",
        symbol="BTC-USDT",
        bar_open_time=BAR,
        direction="close_long",
        quantity=0.25,
        actor="alice",
    )
    assert await store.claim_manual(record) is True
    assert await store.claim_manual(record) is False
    await store.finish_manual(record.intent_id, "approved", None)

    [row] = await store.recent_manual(_PREFIX + "m", 10)
    assert (row.intent_id, row.quantity, row.actor, row.verdict) == (_PREFIX + "manual-1", 0.25, "alice", "approved")
