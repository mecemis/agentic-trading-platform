"""Integration tests for the new barrier_state JSONB column on positions.

Validates the migration 0016 + model column work end-to-end:
* INSERT NULL barrier_state — backward compat for non-triple-barrier strategies
* INSERT JSON barrier_state — read back as a dict
* UPDATE barrier_state — partial mutation (e.g. add opened_at_iso later)

These don't exercise the watchdog rule yet (Day 4) — they only validate
that the schema migration shipped in Day 1 of the Phase B series doesn't
break ORM round-trips.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.integration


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
async def cleanup_sid(db: AsyncSession) -> AsyncIterator[str]:
    """Yield a unique strategy_id, clean up before+after."""
    sid = f"barrier-state-test-{uuid4().hex[:8]}"
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()
    yield sid
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()


@pytest.mark.asyncio
async def test_insert_position_with_null_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """A position without triple-barrier exits has barrier_state = NULL."""
    sid = cleanup_sid
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
                (environment, symbol, strategy_id, side, quantity, avg_entry_price)
            VALUES ('paper', 'BTC-USDT', :sid, 'long', 0.01, 80000.0)
            """
        ),
        {"sid": sid},
    )
    await db.commit()

    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).first()
    assert row is not None
    assert row.barrier_state is None  # explicit NULL — backward compat


@pytest.mark.asyncio
async def test_insert_position_with_json_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """A position opened by a triple-barrier strategy stores SL/TP/time barrier."""
    sid = cleanup_sid
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
                (environment, symbol, strategy_id, side, quantity, avg_entry_price,
                 barrier_state)
            VALUES ('paper', 'SOL-USDT', :sid, 'long', 1.0, 80.0,
                    :state)
            """
        ),
        {
            "sid": sid,
            "state": '{"stop_loss":"76.0","take_profit":"88.0","max_holding_bars":24,"bar_interval_seconds":3600}',
        },
    )
    await db.commit()

    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).first()
    assert row is not None
    assert row.barrier_state == {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 24,
        "bar_interval_seconds": 3600,
    }


@pytest.mark.asyncio
async def test_partial_update_barrier_state_via_jsonb_set(db: AsyncSession, cleanup_sid: str) -> None:
    """opened_at_iso can be appended to barrier_state without losing other keys.

    Day 3 of the Phase B series will set opened_at_iso on insert; this
    test verifies the JSONB shape supports incremental writes if/when
    we extend the state later (e.g. trailing_stop_state).
    """
    sid = cleanup_sid
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
                (environment, symbol, strategy_id, side, quantity, avg_entry_price,
                 barrier_state)
            VALUES ('paper', 'ETH-USDT', :sid, 'short', 0.5, 2400.0,
                    :state)
            """
        ),
        {
            "sid": sid,
            "state": '{"stop_loss":"2500.0","take_profit":"2300.0"}',
        },
    )
    await db.commit()

    # Append a new key via jsonb_set — preserves the existing keys.
    await db.execute(
        text(
            """
            UPDATE portfolio.positions
            SET barrier_state = jsonb_set(
                barrier_state, '{opened_at_iso}',
                '"2026-05-08T10:00:00+00:00"'
            )
            WHERE strategy_id = :sid
            """
        ),
        {"sid": sid},
    )
    await db.commit()

    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).first()
    assert row is not None
    assert row.barrier_state == {
        "stop_loss": "2500.0",
        "take_profit": "2300.0",
        "opened_at_iso": "2026-05-08T10:00:00+00:00",
    }
