"""Integration tests for the periodic mark-to-market in PortfolioStateService.

Pins the contract: ``_mark_to_market_positions`` updates open positions'
``current_price`` and recomputes ``unrealized_pnl`` from the latest 1m
candle close. Stale current_price (set at fill time, then never refreshed)
breaks the watchdog's SL/TP barrier checks; this loop closes that gap.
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
    """The ``_mark_to_market_positions`` method calls ``get_session()`` from
    platform_config; init_db must have run."""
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
async def cleanup(db: AsyncSession) -> AsyncIterator[tuple[str, str]]:
    """Reserve a unique (symbol, strategy_id) for the test."""
    symbol = f"TST{uuid4().hex[:6].upper()}-USDT"
    sid = f"mtm-test-{uuid4().hex[:8]}"
    yield symbol, sid
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.execute(
        text("DELETE FROM market_data.candles WHERE symbol = :symbol"),
        {"symbol": symbol},
    )
    await db.commit()


def _make_service():
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    return PortfolioStateService(settings=PortfolioStateSettings())


@pytest.mark.integration
async def test_mtm_updates_long_position_current_price(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Open long @ 100, latest candle 110 → current_price=110,
    unrealized_pnl = (110-100)*1 = +10."""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('live', :symbol, :sid, 'long', 1, 100, 100, 0, 0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.execute(
        text(
            """
            INSERT INTO market_data.candles
              (exchange, symbol, interval, open_time, close_time,
               open, high, low, close, volume, quote_volume, trade_count)
            VALUES
              ('binance', :symbol, '1m', NOW() - INTERVAL '1 minute', NOW(),
               109, 111, 109, 110, 100, 11000, 50)
            """
        ),
        {"symbol": symbol},
    )
    await db.commit()

    svc = _make_service()
    await svc._mark_to_market_positions("live")  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT current_price, unrealized_pnl FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).one()
    assert float(row.current_price) == pytest.approx(110.0)
    assert float(row.unrealized_pnl) == pytest.approx(10.0)


@pytest.mark.integration
async def test_mtm_updates_short_position_correctly(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Open short @ 100, latest candle 90 → current_price=90,
    unrealized_pnl = (90-100)*1*(-1) = +10 (price down → short profits)."""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('live', :symbol, :sid, 'short', 1, 100, 100, 0, 0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.execute(
        text(
            """
            INSERT INTO market_data.candles
              (exchange, symbol, interval, open_time, close_time,
               open, high, low, close, volume, quote_volume, trade_count)
            VALUES
              ('binance', :symbol, '1m', NOW() - INTERVAL '1 minute', NOW(),
               91, 92, 89, 90, 100, 9000, 50)
            """
        ),
        {"symbol": symbol},
    )
    await db.commit()

    svc = _make_service()
    await svc._mark_to_market_positions("live")  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT current_price, unrealized_pnl FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).one()
    assert float(row.current_price) == pytest.approx(90.0)
    assert float(row.unrealized_pnl) == pytest.approx(10.0)


@pytest.mark.integration
async def test_mtm_skips_flat_positions(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """Flat positions (qty=0) must NOT be updated — they're closed records."""
    symbol, sid = cleanup
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity,
               avg_entry_price, current_price, unrealized_pnl, realized_pnl,
               opened_at, updated_at)
            VALUES
              ('live', :symbol, :sid, 'flat', 0, 100, 100, 0, 0, NOW(), NOW())
            """
        ),
        {"symbol": symbol, "sid": sid},
    )
    await db.execute(
        text(
            """
            INSERT INTO market_data.candles
              (exchange, symbol, interval, open_time, close_time,
               open, high, low, close, volume, quote_volume, trade_count)
            VALUES
              ('binance', :symbol, '1m', NOW() - INTERVAL '1 minute', NOW(),
               109, 111, 109, 110, 100, 11000, 50)
            """
        ),
        {"symbol": symbol},
    )
    await db.commit()

    svc = _make_service()
    await svc._mark_to_market_positions("live")  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT current_price FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).one()
    # Flat row should NOT be touched.
    assert float(row.current_price) == pytest.approx(100.0)


@pytest.mark.integration
async def test_mtm_only_updates_target_env(db: AsyncSession, cleanup: tuple[str, str]) -> None:
    """``env='live'`` MtM tick must NOT touch paper rows for the same symbol."""
    symbol, sid = cleanup
    paper_sid = f"{sid}-paper"
    try:
        await db.execute(
            text(
                """
                INSERT INTO portfolio.positions
                  (environment, symbol, strategy_id, side, quantity,
                   avg_entry_price, current_price, unrealized_pnl, realized_pnl,
                   opened_at, updated_at)
                VALUES
                  ('live', :symbol, :sid, 'long', 1, 100, 100, 0, 0, NOW(), NOW()),
                  ('paper', :symbol, :psid, 'long', 1, 100, 100, 0, 0, NOW(), NOW())
                """
            ),
            {"symbol": symbol, "sid": sid, "psid": paper_sid},
        )
        await db.execute(
            text(
                """
                INSERT INTO market_data.candles
                  (exchange, symbol, interval, open_time, close_time,
                   open, high, low, close, volume, quote_volume, trade_count)
                VALUES
                  ('binance', :symbol, '1m', NOW() - INTERVAL '1 minute', NOW(),
                   109, 111, 109, 110, 100, 11000, 50)
                """
            ),
            {"symbol": symbol},
        )
        await db.commit()

        svc = _make_service()
        await svc._mark_to_market_positions("live")  # noqa: SLF001

        rows = (
            await db.execute(
                text(
                    "SELECT environment, current_price FROM portfolio.positions "
                    "WHERE strategy_id IN (:sid, :psid) ORDER BY environment"
                ),
                {"sid": sid, "psid": paper_sid},
            )
        ).all()
        # live=110 (updated); paper=100 (untouched)
        result = {r.environment: float(r.current_price) for r in rows}
        assert result["live"] == pytest.approx(110.0)
        assert result["paper"] == pytest.approx(100.0)
    finally:
        await db.execute(
            text("DELETE FROM portfolio.positions WHERE strategy_id IN (:sid, :psid)"),
            {"sid": sid, "psid": paper_sid},
        )
        await db.commit()
