"""Integration test pinning the reset_portfolio invariant: cumulative
``realized_pnl`` on position rows is zeroed alongside the balance
reset. Pre-fix, realized_pnl survived resets and produced surreal
state where balance=$100k but summed realized_pnl across positions
was a large loss carried over from before the reset.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncSession


def _db_url() -> str:
    raw = os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL",
        "postgresql+asyncpg://platform:platform@localhost:5432/platform",
    )
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw


@pytest.fixture(autouse=True)
def _init_global_db_once() -> None:
    from platform_config.database import init_db

    init_db(_db_url())


@pytest.fixture()
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(_db_url())
    sm = async_sessionmaker(engine, expire_on_commit=False)
    async with sm() as session:
        yield session
    await engine.dispose()


@pytest.fixture()
async def cleanup(db: AsyncSession) -> AsyncIterator[str]:
    """Reserve a unique env name so we don't trample real paper/live
    rows during the test."""
    env = f"reset-test-{uuid4().hex[:8]}"
    yield env
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE environment = :env"),
        {"env": env},
    )
    await db.execute(
        text("DELETE FROM portfolio.balances WHERE environment = :env"),
        {"env": env},
    )
    await db.commit()


def _make_service():
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    return PortfolioStateService(settings=PortfolioStateSettings())


@pytest.mark.integration
async def test_reset_zeros_realized_pnl_on_positions(db: AsyncSession, cleanup: str) -> None:
    """Seed a position with realized_pnl=-187, run reset, verify
    realized_pnl is now 0."""
    env = cleanup
    sid = f"reset-pnl-test-{uuid4().hex[:8]}"
    try:
        # Seed a position with non-zero realized_pnl + barrier_state.
        await db.execute(
            text(
                """
                INSERT INTO portfolio.positions
                  (environment, symbol, strategy_id, side, quantity,
                   avg_entry_price, current_price, unrealized_pnl, realized_pnl,
                   barrier_state, opened_at, updated_at)
                VALUES
                  (:env, 'BTC-USDT', :sid, 'long', 1, 100, 110, 10, -187,
                   '{"stop_loss": "95"}'::jsonb, NOW(), NOW())
                """
            ),
            {"env": env, "sid": sid},
        )
        # Seed a balance row.
        await db.execute(
            text(
                """
                INSERT INTO portfolio.balances
                  (environment, total_equity, available_balance, margin_used,
                   unrealized_pnl, realized_pnl_today, peak_equity, updated_at)
                VALUES
                  (:env, 50000, 50000, 0, 0, -50000, 100000, NOW())
                """
            ),
            {"env": env},
        )
        await db.commit()

        # Reset.
        svc = _make_service()
        await svc.reset_portfolio(env)

        # Assert: position row exists, side=flat, quantity=0, BOTH
        # unrealized AND realized PnL zeroed, barrier_state cleared.
        row = (
            await db.execute(
                text(
                    """
                    SELECT side, quantity, unrealized_pnl, realized_pnl, barrier_state
                    FROM portfolio.positions
                    WHERE environment = :env AND strategy_id = :sid
                    """
                ),
                {"env": env, "sid": sid},
            )
        ).one()
        assert row.side == "flat"
        assert float(row.quantity) == 0.0
        assert float(row.unrealized_pnl) == 0.0
        assert float(row.realized_pnl) == 0.0
        assert row.barrier_state is None

        # Balance also reset.
        balance = (
            await db.execute(
                text(
                    "SELECT total_equity, available_balance, peak_equity, "
                    "realized_pnl_today FROM portfolio.balances WHERE environment = :env"
                ),
                {"env": env},
            )
        ).one()
        assert float(balance.total_equity) == 100000.0
        assert float(balance.available_balance) == 100000.0
        assert float(balance.peak_equity) == 100000.0
        assert float(balance.realized_pnl_today) == 0.0
    finally:
        await db.execute(
            text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
        await db.commit()


@pytest.mark.integration
async def test_reset_zeros_realized_pnl_on_already_flat_rows(db: AsyncSession, cleanup: str) -> None:
    """A row already at side='flat' but with stale realized_pnl from
    a prior session must ALSO get its realized_pnl zeroed. Pre-fix the
    SELECT filtered to side != 'flat' so already-flat rows kept their
    historic PnL across resets."""
    env = cleanup
    sid = f"flat-stale-pnl-{uuid4().hex[:8]}"
    try:
        await db.execute(
            text(
                """
                INSERT INTO portfolio.positions
                  (environment, symbol, strategy_id, side, quantity,
                   avg_entry_price, current_price, unrealized_pnl, realized_pnl,
                   opened_at, updated_at)
                VALUES
                  (:env, 'ETH-USDT', :sid, 'flat', 0, 0, 0, 0, -42, NOW(), NOW())
                """
            ),
            {"env": env, "sid": sid},
        )
        await db.commit()

        svc = _make_service()
        await svc.reset_portfolio(env)

        row = (
            await db.execute(
                text("SELECT realized_pnl FROM portfolio.positions WHERE environment = :env AND strategy_id = :sid"),
                {"env": env, "sid": sid},
            )
        ).one()
        assert float(row.realized_pnl) == 0.0
    finally:
        await db.execute(
            text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
        await db.commit()
