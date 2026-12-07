"""Integration tests for the operator backtest repository (real Postgres).

Covers the durable-job contracts + the result/trades persistence round-trip that
stubbed-session unit tests can't. Requires a migrated database (tables 0033).
Run with ``pytest -m integration``; CI provides ``DATABASE_URL``. All rows use
``requested_by='itest'`` and are cleaned each test (FK cascade removes results +
trades).
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from backtest_engine_svc.jobs import repository as repo
from backtest_engine_svc.jobs.models import BacktestJobStatus
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration

_REQUESTER = "itest"
_START = datetime(2025, 1, 1, tzinfo=UTC)
_END = datetime(2026, 1, 1, tzinfo=UTC)


def _db_url() -> str:
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    )


async def _cleanup(sm: async_sessionmaker[AsyncSession]) -> None:
    async with sm() as s:
        # Cascades to backtest_results + backtest_trades via FK ON DELETE CASCADE.
        await s.execute(text("DELETE FROM backtest.backtest_jobs WHERE requested_by = :rb"), {"rb": _REQUESTER})
        await s.commit()


@pytest.fixture()
async def sm() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(_db_url())
    maker = async_sessionmaker(engine, expire_on_commit=False)
    await _cleanup(maker)
    yield maker
    await _cleanup(maker)
    await engine.dispose()


def _params(key: str) -> dict[str, object]:
    return {
        "idempotency_key": key,
        "strategy_id": "example-tsmom-v1",
        "strategy_family": "tsmom",
        "strategy_version": "1.0.0",
        "config_source": "baseline",
        "config_snapshot": json.dumps({"lookback_bars": 30}),
        "overrides": None,
        "is_research_override": False,
        "symbol": "ZZZ-USDT",
        "exchange": "binance",
        "market_type": "perp",
        "interval": "1h",
        "start_ts": _START,
        "end_ts": _END,
        "initial_capital": 100_000.0,
        "slippage_bps": 5.0,
        "fee_rate_bps": 10.0,
        "leverage": 1.0,
        "execution_model": "fill_simulator",
        "code_git_sha": "abc123",
        "engine_version": "0.1.0",
        "model_dependencies": json.dumps({"status_label": "LIVE"}),
        "coverage_first": None,
        "coverage_last": None,
        "data_policy": "available_only",
        "requested_by": _REQUESTER,
        "correlation_id": None,
    }


async def _create(sm: async_sessionmaker[AsyncSession], key: str) -> tuple[str, bool]:
    async with sm() as s:
        job, created = await repo.create_or_get(s, params=_params(key))
    return job.id, created


async def test_create_or_get_is_idempotent(sm: async_sessionmaker[AsyncSession]) -> None:
    id1, c1 = await _create(sm, "itest-bt-1")
    id2, c2 = await _create(sm, "itest-bt-1")
    assert c1 is True and c2 is False
    assert id1 == id2


async def test_claim_marks_running(sm: async_sessionmaker[AsyncSession]) -> None:
    await _create(sm, "itest-bt-claim")
    now = datetime.now(UTC)
    async with sm() as s:
        job = await repo.claim_next_queued(s, now=now, lease_seconds=300)
    assert job is not None
    assert job.status == BacktestJobStatus.RUNNING


async def test_persist_and_get_result_round_trip(sm: async_sessionmaker[AsyncSession]) -> None:
    job_id, _ = await _create(sm, "itest-bt-result")
    now = datetime.now(UTC)
    async with sm() as s:
        await repo.claim_next_queued(s, now=now, lease_seconds=300)

    result_fields = repo.result_fields_json(
        {
            "total_trades": 2,
            "net_pnl": 123.45,
            "return_pct": 1.23,
            "sharpe_ratio": 0.9,
            "sortino_ratio": 1.4,
            "max_drawdown_pct": 6.2,
            "win_rate": 0.5,
            "profit_factor": 1.3,
            "avg_trade": 61.7,
            "fees_paid": 4.0,
            "slippage_paid": 2.0,
            "long_count": 1,
            "short_count": 1,
            "long_pnl": 100.0,
            "short_pnl": 23.45,
            "final_equity": 100_123.45,
            "equity_curve": [["2025-01-01T00:00:00+00:00", 100000.0]],
            "drawdown_curve": [["2025-01-01T00:00:00+00:00", 0.0]],
            "per_regime": None,
            "warnings": ["insufficient sample size: 2 trades (< 30)"],
        }
    )
    trades = [
        {
            "seq": 0,
            "direction": "long",
            "entry_at": "2025-01-02T00:00:00+00:00",
            "entry_price": 42000.0,
            "exit_at": "2025-01-03T00:00:00+00:00",
            "exit_price": 42500.0,
            "quantity": 0.1,
            "pnl": 50.0,
            "fee": 2.0,
            "slippage_bps": 5.0,
            "exit_reason": "signal",
        },
        {
            "seq": 1,
            "direction": "short",
            "entry_at": "2025-01-04T00:00:00+00:00",
            "entry_price": 42500.0,
            "exit_at": "2025-01-05T00:00:00+00:00",
            "exit_price": 42200.0,
            "quantity": 0.1,
            "pnl": 30.0,
            "fee": 2.0,
            "slippage_bps": 5.0,
            "exit_reason": "signal",
        },
    ]

    async with sm() as s:
        result_id = await repo.persist_result(s, job_id=job_id, result_fields=result_fields, trades=trades)
    async with sm() as s:
        await repo.mark_terminal(
            s, job_id, status=BacktestJobStatus.COMPLETED, error=None, now=now, result_id=result_id
        )

    async with sm() as s:
        result = await repo.get_result(s, job_id)
    async with sm() as s:
        job = await repo.get_job(s, job_id)

    assert result is not None
    assert int(result["total_trades"]) == 2
    assert len(result["trades"]) == 2
    assert result["trades"][0]["direction"] == "long"
    assert result["warnings"] == ["insufficient sample size: 2 trades (< 30)"]
    assert job is not None
    assert job.status == BacktestJobStatus.COMPLETED
    assert job.result_id == result_id


async def test_request_cancel_and_count(sm: async_sessionmaker[AsyncSession]) -> None:
    job_id, _ = await _create(sm, "itest-bt-cancel")
    now = datetime.now(UTC)
    async with sm() as s:
        cancelled = await repo.request_cancel(s, job_id, now=now)
    async with sm() as s:
        mine = await repo.count_active(s, requested_by=_REQUESTER)
    assert cancelled is True
    assert mine == 0  # the only itest job was just cancelled


async def test_list_jobs_optional_filters(sm: async_sessionmaker[AsyncSession]) -> None:
    # Regression: unfiltered list (all params None) hit asyncpg "could not
    # determine data type of parameter" until the optional filters were cast.
    await _create(sm, "itest-bt-list-1")
    await _create(sm, "itest-bt-list-2")
    async with sm() as s:
        unfiltered = await repo.list_jobs(s, status=None, strategy_id=None, symbol=None, limit=50)
    async with sm() as s:
        by_symbol = await repo.list_jobs(s, status=None, strategy_id=None, symbol="ZZZ-USDT", limit=50)
    assert len(unfiltered) >= 2
    assert all(j.symbol == "ZZZ-USDT" for j in by_symbol)


async def test_result_summaries_list_completed_runs_with_metrics(sm: async_sessionmaker[AsyncSession]) -> None:
    done_id, _ = await _create(sm, "itest-bt-summary-done")
    queued_id, _ = await _create(sm, "itest-bt-summary-queued")
    now = datetime.now(UTC)
    fields = repo.result_fields_json(
        {
            "total_trades": 40,
            "net_pnl": 1500.5,
            "return_pct": 1.5,
            "sharpe_ratio": 1.1,
            "sortino_ratio": 1.6,
            "max_drawdown_pct": 4.2,
            "win_rate": 0.55,
            "profit_factor": 1.4,
            "avg_trade": 37.5,
            "fees_paid": 10.0,
            "slippage_paid": 5.0,
            "long_count": 20,
            "short_count": 20,
            "long_pnl": 900.0,
            "short_pnl": 600.5,
            "final_equity": 101_500.5,
            "equity_curve": [],
            "drawdown_curve": [],
            "per_regime": None,
            "warnings": [],
        }
    )
    async with sm() as s:
        result_id = await repo.persist_result(s, job_id=done_id, result_fields=fields, trades=[])
    async with sm() as s:
        await repo.mark_terminal(
            s, done_id, status=BacktestJobStatus.COMPLETED, error=None, now=now, result_id=result_id
        )

    async with sm() as s:
        runs = await repo.list_result_summaries(s, limit=200)

    mine = [r for r in runs if r["requested_by"] == _REQUESTER]
    assert [r["job_id"] for r in mine] == [done_id]
    run = mine[0]
    assert run["strategy_id"] == "example-tsmom-v1"
    assert run["sharpe_ratio"] == 1.1
    assert run["win_rate"] == 0.55
    assert run["net_pnl"] == 1500.5
    assert run["total_trades"] == 40
    assert "equity_curve" not in run
    assert queued_id not in {r["job_id"] for r in runs}
