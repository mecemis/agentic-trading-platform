"""Persistence for operator backtest jobs, results, and trades (backtest.*).

Same durable-job shape as the candle-backfill repository: idempotent create,
``FOR UPDATE SKIP LOCKED`` claim, lease + stale reclaim. On completion the worker
persists one ``backtest_results`` row plus its ``backtest_trades`` and links it
back onto the job (``result_id``).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import text

from backtest_engine_svc.jobs.models import BacktestJob, BacktestJobStatus

_JOB_COLUMNS = (
    "id, idempotency_key, strategy_id, strategy_family, strategy_version, config_source, "
    "config_snapshot, overrides, is_research_override, symbol, exchange, market_type, interval, "
    "start_ts, end_ts, initial_capital, slippage_bps, fee_rate_bps, leverage, execution_model, "
    "code_git_sha, engine_version, model_dependencies, coverage_first, coverage_last, data_policy, "
    "status, progress_pct, error, requested_by, correlation_id, result_id"
)


def _row_to_job(m: Any) -> BacktestJob:
    return BacktestJob(
        id=str(m["id"]),
        idempotency_key=m["idempotency_key"],
        strategy_id=m["strategy_id"],
        strategy_family=m["strategy_family"],
        strategy_version=m["strategy_version"],
        config_source=m["config_source"],
        config_snapshot=dict(m["config_snapshot"] or {}),
        overrides=dict(m["overrides"]) if m["overrides"] is not None else None,
        is_research_override=bool(m["is_research_override"]),
        symbol=m["symbol"],
        exchange=m["exchange"],
        market_type=m["market_type"],
        interval=m["interval"],
        start_ts=m["start_ts"],
        end_ts=m["end_ts"],
        initial_capital=float(m["initial_capital"]),
        slippage_bps=float(m["slippage_bps"]),
        fee_rate_bps=float(m["fee_rate_bps"]),
        leverage=float(m["leverage"]),
        execution_model=m["execution_model"],
        code_git_sha=m["code_git_sha"],
        engine_version=m["engine_version"],
        data_policy=m["data_policy"],
        status=m["status"],
        progress_pct=float(m["progress_pct"]),
        error=m["error"],
        requested_by=m["requested_by"],
        correlation_id=m["correlation_id"],
        result_id=str(m["result_id"]) if m["result_id"] is not None else None,
        coverage_first=m["coverage_first"],
        coverage_last=m["coverage_last"],
        model_dependencies=dict(m["model_dependencies"] or {}),
    )


_INSERT_JOB_SQL = text(
    f"""
    INSERT INTO backtest.backtest_jobs
        (idempotency_key, strategy_id, strategy_family, strategy_version, config_source,
         config_snapshot, overrides, is_research_override, symbol, exchange, market_type, interval,
         start_ts, end_ts, initial_capital, slippage_bps, fee_rate_bps, leverage, execution_model,
         code_git_sha, engine_version, model_dependencies, coverage_first, coverage_last, data_policy,
         status, requested_by, correlation_id)
    VALUES
        (:idempotency_key, :strategy_id, :strategy_family, :strategy_version, :config_source,
         CAST(:config_snapshot AS jsonb), CAST(:overrides AS jsonb), :is_research_override, :symbol,
         :exchange, :market_type, :interval, :start_ts, :end_ts, :initial_capital, :slippage_bps,
         :fee_rate_bps, :leverage, :execution_model, :code_git_sha, :engine_version,
         CAST(:model_dependencies AS jsonb), :coverage_first, :coverage_last, :data_policy,
         'queued', :requested_by, :correlation_id)
    ON CONFLICT (idempotency_key) DO NOTHING
    RETURNING {_JOB_COLUMNS}
    """
)

_SELECT_JOB_BY_KEY = text(f"SELECT {_JOB_COLUMNS} FROM backtest.backtest_jobs WHERE idempotency_key = :key")
_SELECT_JOB_BY_ID = text(f"SELECT {_JOB_COLUMNS} FROM backtest.backtest_jobs WHERE id = :id")


async def create_or_get(session: Any, *, params: dict[str, Any]) -> tuple[BacktestJob, bool]:
    """Insert a queued backtest job or return the existing one (idempotent)."""
    result = await session.execute(_INSERT_JOB_SQL, params)
    row = result.first()
    if row is not None:
        await session.commit()
        return _row_to_job(row._mapping), True
    existing = await session.execute(_SELECT_JOB_BY_KEY, {"key": params["idempotency_key"]})
    return _row_to_job(existing.first()._mapping), False


async def get_job(session: Any, job_id: str) -> BacktestJob | None:
    result = await session.execute(_SELECT_JOB_BY_ID, {"id": job_id})
    row = result.first()
    return _row_to_job(row._mapping) if row is not None else None


async def get_status(session: Any, job_id: str) -> str | None:
    result = await session.execute(text("SELECT status FROM backtest.backtest_jobs WHERE id = :id"), {"id": job_id})
    row = result.first()
    return row[0] if row is not None else None


_LIST_SQL = text(
    f"""
    SELECT {_JOB_COLUMNS} FROM backtest.backtest_jobs
    WHERE (CAST(:status AS varchar) IS NULL OR status = :status)
      AND (CAST(:strategy_id AS varchar) IS NULL OR strategy_id = :strategy_id)
      AND (CAST(:symbol AS varchar) IS NULL OR symbol = :symbol)
    ORDER BY created_at DESC
    LIMIT :limit
    """
)


async def list_jobs(
    session: Any,
    *,
    status: str | None = None,
    strategy_id: str | None = None,
    symbol: str | None = None,
    limit: int = 50,
) -> list[BacktestJob]:
    result = await session.execute(
        _LIST_SQL, {"status": status, "strategy_id": strategy_id, "symbol": symbol, "limit": limit}
    )
    return [_row_to_job(r._mapping) for r in result.all()]


_CLAIM_SQL = text(
    f"""
    UPDATE backtest.backtest_jobs
    SET status = 'running', started_at = COALESCE(started_at, :now),
        lease_expires_at = :lease_expires, updated_at = :now
    WHERE id = (
        SELECT id FROM backtest.backtest_jobs
        WHERE status = 'queued' ORDER BY created_at
        FOR UPDATE SKIP LOCKED LIMIT 1
    )
    RETURNING {_JOB_COLUMNS}
    """
)


async def claim_next_queued(session: Any, *, now: datetime, lease_seconds: float) -> BacktestJob | None:
    result = await session.execute(_CLAIM_SQL, {"now": now, "lease_expires": now + timedelta(seconds=lease_seconds)})
    row = result.first()
    await session.commit()
    return _row_to_job(row._mapping) if row is not None else None


async def mark_terminal(
    session: Any, job_id: str, *, status: str, error: str | None, now: datetime, result_id: str | None = None
) -> None:
    await session.execute(
        text(
            """
            UPDATE backtest.backtest_jobs
            SET status = :status, error = :error, result_id = COALESCE(:result_id, result_id),
                progress_pct = COALESCE(:final_progress, progress_pct),
                lease_expires_at = NULL, finished_at = :now, updated_at = :now
            WHERE id = :id
            """
        ),
        {
            "id": job_id,
            "status": status,
            "error": error,
            "result_id": result_id,
            # Computed (not CASE WHEN :status=...) to avoid asyncpg deducing two
            # conflicting types for the same bound parameter.
            "final_progress": 100 if status == BacktestJobStatus.COMPLETED else None,
            "now": now,
        },
    )
    await session.commit()


async def request_cancel(session: Any, job_id: str, *, now: datetime) -> bool:
    result = await session.execute(
        text(
            """
            UPDATE backtest.backtest_jobs
            SET status = 'cancelled', lease_expires_at = NULL, finished_at = :now, updated_at = :now
            WHERE id = :id AND status IN ('queued', 'running')
            RETURNING id
            """
        ),
        {"id": job_id, "now": now},
    )
    cancelled = result.first() is not None
    await session.commit()
    return cancelled


async def reclaim_stale(session: Any, *, now: datetime) -> int:
    result = await session.execute(
        text(
            """
            UPDATE backtest.backtest_jobs
            SET status = 'queued', lease_expires_at = NULL, updated_at = :now
            WHERE status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < :now
            RETURNING id
            """
        ),
        {"now": now},
    )
    ids = result.all()
    await session.commit()
    return len(ids)


async def count_active(session: Any, *, requested_by: str | None = None) -> int:
    statuses = list(BacktestJobStatus.ACTIVE)
    if requested_by is None:
        result = await session.execute(
            text("SELECT count(*) FROM backtest.backtest_jobs WHERE status = ANY(:s)"), {"s": statuses}
        )
    else:
        result = await session.execute(
            text("SELECT count(*) FROM backtest.backtest_jobs WHERE status = ANY(:s) AND requested_by = :rb"),
            {"s": statuses, "rb": requested_by},
        )
    row = result.first()
    return int(row[0]) if row is not None else 0


_INSERT_RESULT_SQL = text(
    """
    INSERT INTO backtest.backtest_results
        (job_id, total_trades, net_pnl, return_pct, sharpe_ratio, sortino_ratio, max_drawdown_pct,
         win_rate, profit_factor, avg_trade, fees_paid, slippage_paid, long_count, short_count,
         long_pnl, short_pnl, final_equity, equity_curve, drawdown_curve, per_regime, warnings)
    VALUES
        (:job_id, :total_trades, :net_pnl, :return_pct, :sharpe_ratio, :sortino_ratio, :max_drawdown_pct,
         :win_rate, :profit_factor, :avg_trade, :fees_paid, :slippage_paid, :long_count, :short_count,
         :long_pnl, :short_pnl, :final_equity, CAST(:equity_curve AS jsonb), CAST(:drawdown_curve AS jsonb),
         CAST(:per_regime AS jsonb), CAST(:warnings AS jsonb))
    RETURNING id
    """
)

_INSERT_TRADE_SQL = text(
    """
    INSERT INTO backtest.backtest_trades
        (result_id, seq, direction, entry_at, entry_price, exit_at, exit_price, quantity, pnl, fee,
         slippage_bps, exit_reason)
    VALUES
        (:result_id, :seq, :direction, :entry_at, :entry_price, :exit_at, :exit_price, :quantity, :pnl,
         :fee, :slippage_bps, :exit_reason)
    """
)


def _to_dt(value: Any) -> datetime | None:
    """Parse a TradeRecord ISO-string timestamp into a datetime for TIMESTAMPTZ binding."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


async def persist_result(
    session: Any, *, job_id: str, result_fields: dict[str, Any], trades: list[dict[str, Any]]
) -> str:
    """Insert a result row + its trades; return the new result_id."""
    res = await session.execute(_INSERT_RESULT_SQL, {"job_id": job_id, **result_fields})
    result_id = str(res.first()[0])
    for trade in trades:
        params = {"result_id": result_id, **trade}
        # TradeRecord stamps ISO strings; TIMESTAMPTZ columns need datetimes.
        params["entry_at"] = _to_dt(params.get("entry_at"))
        params["exit_at"] = _to_dt(params.get("exit_at"))
        await session.execute(_INSERT_TRADE_SQL, params)
    await session.commit()
    return result_id


def normalize_numerics(value: Any) -> Any:
    """Recursively convert Decimals to floats for JSON transport.

    NUMERIC columns come back as Decimal, and FastAPI/pydantic v2 serializes
    Decimal as a JSON *string* — the dashboard then crashed calling
    ``.toFixed()`` on it. Metrics are display/analysis values, so float
    precision is fine here; accounting stays NUMERIC in the DB.
    """
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: normalize_numerics(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize_numerics(v) for v in value]
    return value


async def get_result(session: Any, job_id: str) -> dict[str, Any] | None:
    """Return the full result (metrics + trades) for a job, or None."""
    res = await session.execute(
        text("SELECT * FROM backtest.backtest_results WHERE job_id = :jid ORDER BY created_at DESC LIMIT 1"),
        {"jid": job_id},
    )
    row = res.first()
    if row is None:
        return None
    result = dict(row._mapping)
    result_id = result["id"]
    trades_res = await session.execute(
        text("SELECT * FROM backtest.backtest_trades WHERE result_id = :rid ORDER BY seq"),
        {"rid": result_id},
    )
    result["trades"] = [dict(t._mapping) for t in trades_res.all()]
    return cast("dict[str, Any]", normalize_numerics(result))


_RESULT_SUMMARIES_SQL = text(
    """
    SELECT j.id AS job_id, j.strategy_id, j.strategy_family, j.strategy_version, j.symbol,
           j.interval, j.start_ts, j.end_ts, j.initial_capital, j.is_research_override,
           j.requested_by, r.created_at AS completed_at, r.total_trades, r.net_pnl, r.return_pct,
           r.sharpe_ratio, r.sortino_ratio, r.max_drawdown_pct, r.win_rate, r.profit_factor,
           r.warnings
    FROM backtest.backtest_jobs j
    JOIN backtest.backtest_results r ON r.id = j.result_id
    WHERE j.status = 'completed'
    ORDER BY r.created_at DESC
    LIMIT :limit
    """
)


async def list_result_summaries(session: Any, *, limit: int) -> list[dict[str, Any]]:
    """Completed runs with their headline metrics, newest first.

    One query, no curves or trades: what a list of runs needs, where
    :func:`get_result` is one run's full detail.
    """
    result = await session.execute(_RESULT_SUMMARIES_SQL, {"limit": limit})
    runs: list[dict[str, Any]] = []
    for row in result.all():
        run = normalize_numerics(dict(row._mapping))
        run["job_id"] = str(run["job_id"])
        runs.append(run)
    return runs


def result_fields_json(fields: dict[str, Any]) -> dict[str, Any]:
    """Serialize the JSONB-bound fields of a result to JSON strings for binding."""
    out = dict(fields)
    for key in ("equity_curve", "drawdown_curve", "per_regime", "warnings"):
        if key in out:
            out[key] = json.dumps(out[key])
    return out
