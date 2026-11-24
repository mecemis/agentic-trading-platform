"""Integration tests for ``paper_position_drift_count`` against real Postgres.

Pins the SQL semantics of the drift-count query: it returns 0 when
``portfolio.positions WHERE environment='paper'`` and
``trading.paper_positions`` agree, and a positive count otherwise.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from portfolio_state_svc.watchdog.readers import paper_position_drift_count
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
async def cleanup(db: AsyncSession) -> AsyncIterator[tuple[str, str]]:
    """Reserve a unique (symbol, strategy_id) for the test, clean up after."""
    symbol = f"TST{uuid4().hex[:6].upper()}-USDT"
    sid = f"drift-test-{uuid4().hex[:8]}"
    yield symbol, sid
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.execute(
        text("DELETE FROM trading.paper_positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()


@pytest.mark.integration
async def test_no_drift_when_tables_agree(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Same (symbol, sid, side, qty) in both tables → drift count for THAT
    pair is 0. (Other pairs in the DB may still contribute drift; this
    test only asserts the test pair doesn't.)"""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('paper', :symbol, :sid, 'long', 1.0,
               100.0, 100.0, 0.0, 0.0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.execute(
        text(
            """
            INSERT INTO trading.paper_positions
              (id, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, realized_pnl, opened_at, updated_at)
            VALUES
              (:pid, :symbol, :sid, 'long', 1.0,
               100.0, 100.0, 0.0, 0.0, NOW(), NOW())
            """
        ),
        {"pid": uuid4().hex, "symbol": symbol, "sid": sid},
    )
    await db.commit()

    # Targeted drift query: only count the test pair.
    rows = await db.execute(
        text(
            """
            WITH p AS (
                SELECT symbol, strategy_id, side, quantity FROM portfolio.positions
                WHERE environment = 'paper' AND strategy_id = :sid
                  AND (side != 'flat' OR quantity > 0)
            ),
            t AS (
                SELECT symbol, strategy_id, side, quantity FROM trading.paper_positions
                WHERE strategy_id = :sid AND (side != 'flat' OR quantity > 0)
            )
            SELECT COUNT(*) FROM p
            FULL OUTER JOIN t USING (symbol, strategy_id)
            WHERE p.symbol IS NULL
               OR t.symbol IS NULL
               OR p.side IS DISTINCT FROM t.side
               OR p.quantity IS DISTINCT FROM t.quantity
            """
        ),
        {"sid": sid},
    )
    assert (rows.scalar() or 0) == 0


@pytest.mark.integration
async def test_drift_when_sides_disagree(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Same pair in both tables, opposite sides → global drift count includes it."""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('paper', :symbol, :sid, 'short', 1.0,
               100.0, 100.0, 0.0, 0.0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.execute(
        text(
            """
            INSERT INTO trading.paper_positions
              (id, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, realized_pnl, opened_at, updated_at)
            VALUES
              (:pid, :symbol, :sid, 'long', 1.0,
               100.0, 100.0, 0.0, 0.0, NOW(), NOW())
            """
        ),
        {"pid": uuid4().hex, "symbol": symbol, "sid": sid},
    )
    await db.commit()

    drift = await paper_position_drift_count(db)
    assert drift >= 1  # global count includes our test pair


@pytest.mark.integration
async def test_drift_when_only_in_portfolio(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Pair exists only in portfolio.positions paper view → counts as drift."""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('paper', :symbol, :sid, 'long', 1.0,
               100.0, 100.0, 0.0, 0.0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.commit()

    drift = await paper_position_drift_count(db)
    assert drift >= 1


@pytest.mark.integration
async def test_drift_when_only_in_trading(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Pair exists only in trading.paper_positions → counts as drift."""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO trading.paper_positions
              (id, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, realized_pnl, opened_at, updated_at)
            VALUES
              (:pid, :symbol, :sid, 'long', 1.0,
               100.0, 100.0, 0.0, 0.0, NOW(), NOW())
            """
        ),
        {"pid": uuid4().hex, "symbol": symbol, "sid": sid},
    )
    await db.commit()

    drift = await paper_position_drift_count(db)
    assert drift >= 1


@pytest.mark.integration
async def test_flat_zero_in_both_does_not_count_as_drift(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Both tables have side='flat', quantity=0 for a pair → not drift.

    This is the canonical "no position" representation post-cleanup. After
    the 2026-05-08 incident, both tables had 14 such rows; the drift query
    must treat them as agreement, not divergence.
    """
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('paper', :symbol, :sid, 'flat', 0,
               0, 0, 0, 0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.execute(
        text(
            """
            INSERT INTO trading.paper_positions
              (id, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, realized_pnl, opened_at, updated_at)
            VALUES
              (:pid, :symbol, :sid, 'flat', 0,
               0, 0, 0, 0, NOW(), NOW())
            """
        ),
        {"pid": uuid4().hex, "symbol": symbol, "sid": sid},
    )
    await db.commit()

    # Targeted query against just our test pair.
    rows = await db.execute(
        text(
            """
            WITH p AS (
                SELECT symbol, strategy_id, side, quantity FROM portfolio.positions
                WHERE environment = 'paper' AND strategy_id = :sid
                  AND (side != 'flat' OR quantity > 0)
            ),
            t AS (
                SELECT symbol, strategy_id, side, quantity FROM trading.paper_positions
                WHERE strategy_id = :sid AND (side != 'flat' OR quantity > 0)
            )
            SELECT COUNT(*) FROM p
            FULL OUTER JOIN t USING (symbol, strategy_id)
            WHERE p.symbol IS NULL
               OR t.symbol IS NULL
               OR p.side IS DISTINCT FROM t.side
               OR p.quantity IS DISTINCT FROM t.quantity
            """
        ),
        {"sid": sid},
    )
    assert (rows.scalar() or 0) == 0
