"""Integration tests for the candle-backfill repository (real Postgres).

Exercise the durable-job contracts that unit tests (which stub the session)
can't: idempotent create, ``FOR UPDATE SKIP LOCKED`` claim + running-exclusion,
progress/cursor persistence, lease-based stale reclaim (resume), terminal marks,
cancel, and active counts.

Requires a migrated database (``alembic upgrade head`` → tables 0032). Run with
``pytest -m integration``; CI provides ``timescale/timescaledb:latest-pg16`` and
``DATABASE_URL``. All rows use ``requested_by='itest'`` and are cleaned each test.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.backfill import repository as repo
from market_data_svc.backfill.fetcher import store_chunk
from market_data_svc.backfill.models import BackfillStatus
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_REQUESTER = "itest"
_START = datetime(2025, 1, 1, tzinfo=UTC)
_END = datetime(2025, 2, 1, tzinfo=UTC)


def _db_url() -> str:
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    )


async def _cleanup(sm: async_sessionmaker[AsyncSession]) -> None:
    async with sm() as s:
        await s.execute(
            text("DELETE FROM market_data.candle_backfill_jobs WHERE requested_by = :rb"), {"rb": _REQUESTER}
        )
        await s.commit()


@pytest.fixture()
async def sm() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(_db_url())
    maker = async_sessionmaker(engine, expire_on_commit=False)
    await _cleanup(maker)
    yield maker
    await _cleanup(maker)
    await engine.dispose()


async def _create(sm: async_sessionmaker[AsyncSession], key: str) -> tuple[str, bool]:
    async with sm() as s:
        job, created = await repo.create_or_get(
            s,
            idempotency_key=key,
            exchange="binance",
            symbol="ZZZ-USDT",
            binance_symbol="ZZZUSDT",
            interval="1h",
            requested_interval="1h",
            market_type="perp",
            mode="requested_range",
            requested_start=_START,
            requested_end=_END,
            expected_candles=744,
            gaps_remaining_json="[]",
            requested_by=_REQUESTER,
            correlation_id=None,
        )
    return job.id, created


async def test_create_or_get_is_idempotent(sm: async_sessionmaker[AsyncSession]) -> None:
    id1, created1 = await _create(sm, "itest-key-1")
    id2, created2 = await _create(sm, "itest-key-1")
    assert created1 is True
    assert created2 is False
    assert id1 == id2


async def test_claim_marks_running_and_excludes_it(sm: async_sessionmaker[AsyncSession]) -> None:
    await _create(sm, "itest-a")
    await _create(sm, "itest-b")
    now = datetime.now(UTC)
    async with sm() as s:
        first = await repo.claim_next_queued(s, now=now, lease_seconds=120)
    async with sm() as s:
        second = await repo.claim_next_queued(s, now=now, lease_seconds=120)
    async with sm() as s:
        third = await repo.claim_next_queued(s, now=now, lease_seconds=120)
    assert first is not None and first.status == BackfillStatus.RUNNING
    assert second is not None and second.id != first.id
    assert third is None  # both claimed → running → not re-picked


async def test_save_progress_persists_cursor(sm: async_sessionmaker[AsyncSession]) -> None:
    job_id, _ = await _create(sm, "itest-progress")
    now = datetime.now(UTC)
    async with sm() as s:
        await repo.claim_next_queued(s, now=now, lease_seconds=120)
    cursor = _START + timedelta(days=10)
    async with sm() as s:
        await repo.save_progress(
            s,
            job_id,
            cursor=cursor,
            fetched=300,
            inserted=295,
            skipped=5,
            progress_pct=40.0,
            now=now,
            lease_seconds=120,
        )
    async with sm() as s:
        job = await repo.get_job(s, job_id)
    assert job is not None
    assert job.candles_inserted == 295
    assert job.progress_pct == 40.0
    assert job.cursor_open_time == cursor


async def test_reclaim_stale_requeues_and_preserves_cursor(sm: async_sessionmaker[AsyncSession]) -> None:
    job_id, _ = await _create(sm, "itest-stale")
    now = datetime.now(UTC)
    # Claim with an already-expired lease so the job is immediately stale.
    async with sm() as s:
        await repo.claim_next_queued(s, now=now, lease_seconds=-10)
    cursor = _START + timedelta(days=5)
    async with sm() as s:
        await repo.save_progress(
            s,
            job_id,
            cursor=cursor,
            fetched=100,
            inserted=100,
            skipped=0,
            progress_pct=15.0,
            now=now,
            lease_seconds=-10,
        )
    async with sm() as s:
        reclaimed = await repo.reclaim_stale(s, now=now)
    async with sm() as s:
        job = await repo.get_job(s, job_id)
    assert reclaimed >= 1
    assert job is not None
    assert job.status == BackfillStatus.QUEUED
    assert job.cursor_open_time == cursor  # resumes from where it left off


async def test_mark_terminal_completed(sm: async_sessionmaker[AsyncSession]) -> None:
    job_id, _ = await _create(sm, "itest-done")
    now = datetime.now(UTC)
    async with sm() as s:
        await repo.claim_next_queued(s, now=now, lease_seconds=120)
    async with sm() as s:
        await repo.mark_terminal(
            s,
            job_id,
            status=BackfillStatus.COMPLETED,
            fetched=744,
            inserted=744,
            skipped=0,
            gaps_remaining_json="[]",
            error=None,
            now=now,
        )
    async with sm() as s:
        job = await repo.get_job(s, job_id)
    assert job is not None
    assert job.status == BackfillStatus.COMPLETED
    assert job.progress_pct == 100


async def test_request_cancel(sm: async_sessionmaker[AsyncSession]) -> None:
    job_id, _ = await _create(sm, "itest-cancel")
    now = datetime.now(UTC)
    async with sm() as s:
        cancelled = await repo.request_cancel(s, job_id, now=now)
    async with sm() as s:
        again = await repo.request_cancel(s, job_id, now=now)
    assert cancelled is True
    assert again is False  # already terminal


async def test_count_active_scoped_by_requester(sm: async_sessionmaker[AsyncSession]) -> None:
    await _create(sm, "itest-c1")
    await _create(sm, "itest-c2")
    async with sm() as s:
        mine = await repo.count_active(s, requested_by=_REQUESTER)
    assert mine >= 2


async def test_list_jobs_no_filter_and_status_filter(sm: async_sessionmaker[AsyncSession]) -> None:
    # Regression: status=None hit asyncpg "could not determine data type of
    # parameter" until the optional filter was cast.
    await _create(sm, "itest-list-1")
    await _create(sm, "itest-list-2")
    async with sm() as s:
        unfiltered = await repo.list_jobs(s, status=None, limit=50)
    async with sm() as s:
        queued = await repo.list_jobs(s, status=BackfillStatus.QUEUED, limit=50)
    assert len([j for j in unfiltered if j.requested_by == _REQUESTER]) >= 2
    assert all(j.status == BackfillStatus.QUEUED for j in queued if j.requested_by == _REQUESTER)


async def test_store_chunk_counts_actual_inserts(sm: async_sessionmaker[AsyncSession]) -> None:
    """Regression: asyncpg reports rowcount=-1 for ON CONFLICT DO NOTHING, so the
    inserted counter was garbage (negative). Verify it now counts real inserts."""
    ex, sym, itv = "binance", "ZZZTEST-USDT", "1m"
    base = 1_700_000_000_000  # 2023; far below now_ms so nothing is treated as open
    now_ms = 2_000_000_000_000

    def kline(open_ms: int) -> list[object]:
        return [open_ms, "1", "1", "1", "1", "1", open_ms + 59_999, "1", 1]

    async def cleanup() -> None:
        async with sm() as s:
            await s.execute(
                text("DELETE FROM market_data.candles WHERE exchange = :e AND symbol = :s"), {"e": ex, "s": sym}
            )
            await s.commit()

    await cleanup()
    try:
        rows = [kline(base + i * 60_000) for i in range(3)]
        async with sm() as s:
            first = await store_chunk(s, rows, symbol=sym, interval=itv, exchange=ex, now_ms=now_ms)
        assert first.inserted == 3  # all new

        async with sm() as s:
            again = await store_chunk(s, rows, symbol=sym, interval=itv, exchange=ex, now_ms=now_ms)
        assert again.inserted == 0  # all already present

        # 2 new + 1 already present → 2
        mixed = [kline(base + i * 60_000) for i in (2, 3, 4)]
        async with sm() as s:
            part = await store_chunk(s, mixed, symbol=sym, interval=itv, exchange=ex, now_ms=now_ms)
        assert part.inserted == 2
    finally:
        await cleanup()
