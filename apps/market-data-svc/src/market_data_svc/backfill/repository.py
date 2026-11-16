"""Persistence for candle-backfill jobs (market_data.candle_backfill_jobs).

Thin SQLAlchemy-Core layer. The dispatcher claims work with
``FOR UPDATE SKIP LOCKED`` so multiple workers/replicas never grab the same job,
and a lease + ``reclaim_stale`` returns a crashed ``running`` job to ``queued``
(its ``cursor_open_time`` is preserved, so it resumes rather than restarts).

``create_or_get`` is idempotent on ``idempotency_key``: a duplicate request
returns the existing job instead of inserting a second one.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text

from market_data_svc.backfill.models import BackfillJob, BackfillStatus

_COLUMNS = (
    "id, idempotency_key, exchange, symbol, binance_symbol, interval, requested_interval, "
    "market_type, mode, requested_start, requested_end, status, progress_pct, cursor_open_time, "
    "expected_candles, candles_fetched, candles_inserted, candles_skipped, gaps_remaining, "
    "error, requested_by, correlation_id"
)


def _row_to_job(m: Any) -> BackfillJob:
    """Map a Row/Mapping (keyed access) to a :class:`BackfillJob`."""
    return BackfillJob(
        id=str(m["id"]),
        idempotency_key=m["idempotency_key"],
        exchange=m["exchange"],
        symbol=m["symbol"],
        binance_symbol=m["binance_symbol"],
        interval=m["interval"],
        requested_interval=m["requested_interval"],
        market_type=m["market_type"],
        mode=m["mode"],
        requested_start=m["requested_start"],
        requested_end=m["requested_end"],
        status=m["status"],
        progress_pct=float(m["progress_pct"]),
        cursor_open_time=m["cursor_open_time"],
        expected_candles=int(m["expected_candles"]),
        candles_fetched=int(m["candles_fetched"]),
        candles_inserted=int(m["candles_inserted"]),
        candles_skipped=int(m["candles_skipped"]),
        gaps_remaining=list(m["gaps_remaining"] or []),
        error=m["error"],
        requested_by=m["requested_by"],
        correlation_id=m["correlation_id"],
    )


_INSERT_SQL = text(
    f"""
    INSERT INTO market_data.candle_backfill_jobs
        (idempotency_key, exchange, symbol, binance_symbol, interval, requested_interval,
         market_type, mode, requested_start, requested_end, status, expected_candles,
         gaps_remaining, requested_by, correlation_id)
    VALUES
        (:idempotency_key, :exchange, :symbol, :binance_symbol, :interval, :requested_interval,
         :market_type, :mode, :requested_start, :requested_end, 'queued', :expected_candles,
         CAST(:gaps_remaining AS jsonb), :requested_by, :correlation_id)
    ON CONFLICT (idempotency_key) DO NOTHING
    RETURNING {_COLUMNS}
    """
)

_SELECT_BY_KEY_SQL = text(f"SELECT {_COLUMNS} FROM market_data.candle_backfill_jobs WHERE idempotency_key = :key")
_SELECT_BY_ID_SQL = text(f"SELECT {_COLUMNS} FROM market_data.candle_backfill_jobs WHERE id = :id")


async def create_or_get(
    session: Any,
    *,
    idempotency_key: str,
    exchange: str,
    symbol: str,
    binance_symbol: str,
    interval: str,
    requested_interval: str,
    market_type: str,
    mode: str,
    requested_start: datetime,
    requested_end: datetime,
    expected_candles: int,
    gaps_remaining_json: str,
    requested_by: str,
    correlation_id: str | None,
) -> tuple[BackfillJob, bool]:
    """Insert a queued job or return the existing one for this idempotency key.

    Returns ``(job, created)``.
    """
    params = {
        "idempotency_key": idempotency_key,
        "exchange": exchange,
        "symbol": symbol,
        "binance_symbol": binance_symbol,
        "interval": interval,
        "requested_interval": requested_interval,
        "market_type": market_type,
        "mode": mode,
        "requested_start": requested_start,
        "requested_end": requested_end,
        "expected_candles": expected_candles,
        "gaps_remaining": gaps_remaining_json,
        "requested_by": requested_by,
        "correlation_id": correlation_id,
    }
    result = await session.execute(_INSERT_SQL, params)
    row = result.first()
    if row is not None:
        await session.commit()
        return _row_to_job(row._mapping), True
    # Conflict → return the existing job.
    existing = await session.execute(_SELECT_BY_KEY_SQL, {"key": idempotency_key})
    erow = existing.first()
    return _row_to_job(erow._mapping), False


async def get_job(session: Any, job_id: str) -> BackfillJob | None:
    result = await session.execute(_SELECT_BY_ID_SQL, {"id": job_id})
    row = result.first()
    return _row_to_job(row._mapping) if row is not None else None


async def get_status(session: Any, job_id: str) -> str | None:
    result = await session.execute(
        text("SELECT status FROM market_data.candle_backfill_jobs WHERE id = :id"), {"id": job_id}
    )
    row = result.first()
    return row[0] if row is not None else None


_LIST_SQL = text(
    f"""
    SELECT {_COLUMNS} FROM market_data.candle_backfill_jobs
    WHERE (CAST(:status AS varchar) IS NULL OR status = :status)
    ORDER BY created_at DESC
    LIMIT :limit
    """
)


async def list_jobs(session: Any, *, status: str | None = None, limit: int = 50) -> list[BackfillJob]:
    result = await session.execute(_LIST_SQL, {"status": status, "limit": limit})
    return [_row_to_job(r._mapping) for r in result.all()]


_CLAIM_SQL = text(
    f"""
    UPDATE market_data.candle_backfill_jobs
    SET status = 'running',
        started_at = COALESCE(started_at, :now),
        lease_expires_at = :lease_expires,
        updated_at = :now
    WHERE id = (
        SELECT id FROM market_data.candle_backfill_jobs
        WHERE status = 'queued'
        ORDER BY created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING {_COLUMNS}
    """
)


async def claim_next_queued(session: Any, *, now: datetime, lease_seconds: float) -> BackfillJob | None:
    """Atomically claim the oldest queued job (SKIP LOCKED), lease it, mark running."""
    result = await session.execute(_CLAIM_SQL, {"now": now, "lease_expires": now + timedelta(seconds=lease_seconds)})
    row = result.first()
    await session.commit()
    return _row_to_job(row._mapping) if row is not None else None


_SAVE_PROGRESS_SQL = text(
    """
    UPDATE market_data.candle_backfill_jobs
    SET cursor_open_time = :cursor,
        candles_fetched = :fetched,
        candles_inserted = :inserted,
        candles_skipped = :skipped,
        progress_pct = :progress_pct,
        lease_expires_at = :lease_expires,
        updated_at = :now
    WHERE id = :id AND status = 'running'
    """
)


async def save_progress(
    session: Any,
    job_id: str,
    *,
    cursor: datetime,
    fetched: int,
    inserted: int,
    skipped: int,
    progress_pct: float,
    now: datetime,
    lease_seconds: float,
) -> None:
    await session.execute(
        _SAVE_PROGRESS_SQL,
        {
            "id": job_id,
            "cursor": cursor,
            "fetched": fetched,
            "inserted": inserted,
            "skipped": skipped,
            "progress_pct": progress_pct,
            "lease_expires": now + timedelta(seconds=lease_seconds),
            "now": now,
        },
    )
    await session.commit()


_MARK_TERMINAL_SQL = text(
    """
    UPDATE market_data.candle_backfill_jobs
    SET status = :status,
        error = :error,
        candles_fetched = :fetched,
        candles_inserted = :inserted,
        candles_skipped = :skipped,
        gaps_remaining = CAST(:gaps_remaining AS jsonb),
        progress_pct = COALESCE(:final_progress, progress_pct),
        lease_expires_at = NULL,
        finished_at = :now,
        updated_at = :now
    WHERE id = :id
    """
)


async def mark_terminal(
    session: Any,
    job_id: str,
    *,
    status: str,
    fetched: int,
    inserted: int,
    skipped: int,
    gaps_remaining_json: str,
    error: str | None,
    now: datetime,
) -> None:
    await session.execute(
        _MARK_TERMINAL_SQL,
        {
            "id": job_id,
            "status": status,
            "error": error,
            "fetched": fetched,
            "inserted": inserted,
            "skipped": skipped,
            "gaps_remaining": gaps_remaining_json,
            # Computed here (not via CASE WHEN :status=...) so asyncpg doesn't
            # deduce two conflicting types for the same bound parameter.
            "final_progress": 100 if status == BackfillStatus.COMPLETED else None,
            "now": now,
        },
    )
    await session.commit()


_CANCEL_SQL = text(
    """
    UPDATE market_data.candle_backfill_jobs
    SET status = 'cancelled', lease_expires_at = NULL, finished_at = :now, updated_at = :now
    WHERE id = :id AND status IN ('queued', 'running', 'paused')
    RETURNING id
    """
)


async def request_cancel(session: Any, job_id: str, *, now: datetime) -> bool:
    """Cancel a queued/running/paused job. Returns True if a row was cancelled."""
    result = await session.execute(_CANCEL_SQL, {"id": job_id, "now": now})
    cancelled = result.first() is not None
    await session.commit()
    return cancelled


_RECLAIM_SQL = text(
    """
    UPDATE market_data.candle_backfill_jobs
    SET status = 'queued', lease_expires_at = NULL, updated_at = :now
    WHERE status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < :now
    RETURNING id
    """
)


async def reclaim_stale(session: Any, *, now: datetime) -> int:
    """Return crashed (lease-expired) running jobs to queued; they resume from cursor."""
    result = await session.execute(_RECLAIM_SQL, {"now": now})
    ids = result.all()
    await session.commit()
    return len(ids)


async def count_active(session: Any, *, requested_by: str | None = None) -> int:
    """Count queued/running/paused jobs, optionally scoped to one requester."""
    statuses = tuple(BackfillStatus.ACTIVE)
    if requested_by is None:
        result = await session.execute(
            text("SELECT count(*) FROM market_data.candle_backfill_jobs WHERE status = ANY(:statuses)"),
            {"statuses": list(statuses)},
        )
    else:
        result = await session.execute(
            text(
                "SELECT count(*) FROM market_data.candle_backfill_jobs "
                "WHERE status = ANY(:statuses) AND requested_by = :rb"
            ),
            {"statuses": list(statuses), "rb": requested_by},
        )
    row = result.first()
    return int(row[0]) if row is not None else 0
