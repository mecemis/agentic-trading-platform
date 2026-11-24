"""End-to-end watchdog smoke: seeded violations → check_once → log + counters."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.scheduler import check_once
from portfolio_state_svc.watchdog.wiring import build_default_watchdog_deps
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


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
    sid = f"e2e-watchdog-{uuid4().hex[:8]}"
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.execute(
        text("DELETE FROM trading.paper_positions WHERE strategy_id = :sid"),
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
        text("DELETE FROM trading.paper_positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.execute(
        text("DELETE FROM evaluation.evaluation_reports WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()


@pytest.mark.integration
async def test_check_once_detects_seeded_stale_position(
    db: AsyncSession,
    cleanup: str,
) -> None:
    """Seed a paper stale position, mirrored in trading.paper_positions so the
    paper-drift guard does not filter it out as drift."""
    sid = cleanup
    now = datetime.now(UTC)
    opened = now - timedelta(hours=200)

    await db.execute(
        text("""
        INSERT INTO portfolio.positions
          (environment, symbol, strategy_id, side, quantity, avg_entry_price,
           current_price, unrealized_pnl, opened_at, updated_at)
        VALUES
          ('paper', 'BTC-USDT', :sid, 'long', 1.5, 50000.0, 50000.0, 0.0,
           :opened, :now)
    """),
        {"sid": sid, "opened": opened, "now": now},
    )
    await db.execute(
        text("""
        INSERT INTO trading.paper_positions
          (id, symbol, strategy_id, side, quantity, avg_entry_price,
           current_price, opened_at, updated_at)
        VALUES
          (:pid, 'BTC-USDT', :sid, 'long', 1.5, 50000.0, 50000.0, :opened, :now)
    """),
        {"pid": f"pos-{sid}", "sid": sid, "opened": opened, "now": now},
    )
    await db.commit()

    settings = PortfolioStateSettings(watchdog_enabled=True)
    deps, engine = build_default_watchdog_deps(settings, clock=lambda: now)
    try:
        summary = await check_once(deps, settings=settings)
        assert summary.violations_found >= 1
        assert summary.by_kind.get("stale_position", 0) >= 1
    finally:
        await engine.dispose()
