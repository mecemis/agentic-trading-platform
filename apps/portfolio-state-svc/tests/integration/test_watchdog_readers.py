"""Integration tests for watchdog readers (real Postgres)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from portfolio_state_svc.watchdog.readers import (
    degraded_strategies,
    open_positions,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def _db_url() -> str:
    raw = os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL",
        "postgresql+asyncpg://platform:platform@localhost:5432/platform",
    )
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw


@pytest.fixture()
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(_db_url())
    sm = async_sessionmaker(engine, expire_on_commit=False)
    async with sm() as session:
        yield session
    await engine.dispose()


@pytest.fixture()
async def cleanup(db: AsyncSession) -> AsyncIterator[str]:
    sid = f"watchdog-test-{uuid4().hex[:8]}"
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.execute(
        text("DELETE FROM evaluation.evaluation_reports WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()
    yield sid
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.execute(
        text("DELETE FROM evaluation.evaluation_reports WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()


@pytest.mark.integration
async def test_open_positions_filters_flat_and_zero_qty(
    db: AsyncSession,
    cleanup: str,
) -> None:
    sid = cleanup
    now = datetime.now(UTC)
    await db.execute(
        text("""
        INSERT INTO portfolio.positions
          (environment, symbol, strategy_id, side, quantity, avg_entry_price,
           current_price, unrealized_pnl, opened_at, updated_at)
        VALUES
          ('paper', 'BTC-USDT', :sid, 'long', 1.5, 50000.0, 51000.0, 1500.0, :opened, :now),
          ('paper', 'ETH-USDT', :sid, 'flat', 0.0, 0.0, 0.0, 0.0, NULL, :now)
    """),
        {"sid": sid, "opened": now - timedelta(hours=2), "now": now},
    )
    await db.commit()

    rows = await open_positions(db)
    matching = [r for r in rows if r.strategy_id == sid]
    assert len(matching) == 1
    assert matching[0].symbol == "BTC-USDT"
    assert matching[0].side == "long"


@pytest.mark.integration
async def test_degraded_strategies_returns_recent_only(
    db: AsyncSession,
    cleanup: str,
) -> None:
    sid = cleanup
    now = datetime.now(UTC)
    await db.execute(
        text("""
        INSERT INTO evaluation.evaluation_reports
          (strategy_id, environment, evaluation_type, period_start, period_end,
           total_trades, winning_trades, losing_trades, win_rate,
           total_pnl, total_fees, net_pnl, max_drawdown_pct,
           is_degraded, degradation_reason, drift_flags, evaluated_at)
        VALUES
          (:sid, 'paper', 'sandbox', :p1, :p1, 5, 1, 4, 0.2, -100, 5, -105, 12.0,
           true, 'low_sharpe', '[]'::jsonb, :recent),
          (:sid, 'paper', 'sandbox', :p2, :p2, 5, 1, 4, 0.2, -100, 5, -105, 12.0,
           true, 'old', '[]'::jsonb, :stale)
    """),
        {
            "sid": sid,
            "p1": now - timedelta(hours=2),
            "p2": now - timedelta(days=10),
            "recent": now - timedelta(hours=1),
            "stale": now - timedelta(days=10),
        },
    )
    await db.commit()

    out = await degraded_strategies(db, lookback_hours=24)
    assert sid in out
    since, reason = out[sid]
    assert reason == "low_sharpe"  # most recent wins
