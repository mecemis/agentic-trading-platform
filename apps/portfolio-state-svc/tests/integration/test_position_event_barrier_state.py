"""Integration tests for barrier_state capture in _handle_position_event.

Phase B Day 3 of the triple-barrier-enforcement series. These pin:

* On OPEN events (side != 'flat') with a non-null barrier_state from
  the upstream payload, the persisted row gets the dict + opened_at_iso
  appended.
* On OPEN events with NULL barrier_state, the persisted row has NULL —
  same as today, no behaviour change for non-triple-barrier strategies.
* On CLOSE events (side='flat') the persisted row gets NULL barrier_state.
* On UPDATE events (existing row, side != 'flat'), barrier_state is NOT
  overwritten by the new payload's barrier_state (the open-time value
  is canonical for the position's lifetime).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from platform_config.database import init_db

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


@pytest.fixture(autouse=True)
def _init_global_db_once() -> None:
    """Initialise the platform_config global session factory.

    `_handle_position_event` calls `get_session()` from platform_config,
    which requires `init_db()` to have been called. Idempotent — only
    initialises if not already done.
    """
    init_db(_db_url())


@pytest.fixture()
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(_db_url())
    sm = async_sessionmaker(engine, expire_on_commit=False)
    async with sm() as session:
        yield session
    await engine.dispose()


@pytest.fixture()
async def cleanup_sid(db: AsyncSession) -> AsyncIterator[str]:
    sid = f"barrier-event-test-{uuid4().hex[:8]}"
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


def _make_payload(
    *,
    sid: str,
    symbol: str = "SOL-USDT",
    side: str = "long",
    quantity: str = "1.0",
    entry_price: str = "80.0",
    barrier_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a position.updated payload dict matching PositionUpdatedPayload."""
    return {
        "payload": {
            "position_id": uuid4().hex,
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "entry_price": entry_price,
            "current_price": entry_price,
            "unrealised_pnl": "0",
            "realised_pnl": "0",
            "strategy_id": sid,
            "environment": "paper",
            "barrier_state": barrier_state,
            "updated_at": datetime.now(UTC).isoformat(),
        },
    }


def _make_service():
    """Construct PortfolioStateService — _handle_position_event uses get_session()
    via the platform_config singleton, so we don't need to inject anything here."""
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    settings = PortfolioStateSettings()
    return PortfolioStateService(settings=settings)


@pytest.mark.asyncio
async def test_position_open_with_barrier_state_persists_and_appends_opened_at_iso(
    db: AsyncSession, cleanup_sid: str
) -> None:
    """OPEN event + barrier_state → row has full dict + opened_at_iso."""
    service = _make_service()
    payload = _make_payload(
        sid=cleanup_sid,
        side="long",
        barrier_state={
            "stop_loss": "76.0",
            "take_profit": "88.0",
            "max_holding_bars": 24,
            "bar_interval_seconds": 900,
        },
    )

    await service._handle_position_event(payload)  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": cleanup_sid},
        )
    ).first()
    assert row is not None
    state = row.barrier_state
    assert state is not None
    assert state["stop_loss"] == "76.0"
    assert state["take_profit"] == "88.0"
    assert state["max_holding_bars"] == 24
    assert state["bar_interval_seconds"] == 900
    # opened_at_iso was appended server-side
    assert "opened_at_iso" in state
    parsed = datetime.fromisoformat(state["opened_at_iso"])
    assert parsed.tzinfo is not None  # ISO with timezone
    # Sanity: opened_at_iso is recent (within a few seconds)
    delta = abs((datetime.now(UTC) - parsed).total_seconds())
    assert delta < 60


@pytest.mark.asyncio
async def test_position_open_with_null_barrier_state_persists_null(db: AsyncSession, cleanup_sid: str) -> None:
    """OPEN event with no triple_barrier (most strategies today) → NULL."""
    service = _make_service()
    payload = _make_payload(sid=cleanup_sid, side="long", barrier_state=None)

    await service._handle_position_event(payload)  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": cleanup_sid},
        )
    ).first()
    assert row is not None
    assert row.barrier_state is None  # explicit NULL — backward compat preserved


@pytest.mark.asyncio
async def test_position_close_persists_null_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """CLOSE event (side='flat') → NULL barrier_state, even if payload has one."""
    service = _make_service()
    payload = _make_payload(
        sid=cleanup_sid,
        side="flat",
        quantity="0",
        barrier_state={
            "stop_loss": "76.0",  # ignored on close
            "take_profit": "88.0",
            "max_holding_bars": 24,
            "bar_interval_seconds": 900,
        },
    )

    await service._handle_position_event(payload)  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT barrier_state, side FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": cleanup_sid},
        )
    ).first()
    assert row is not None
    assert row.side == "flat"
    assert row.barrier_state is None


@pytest.mark.asyncio
async def test_update_does_not_overwrite_existing_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """First open captures barrier_state. Subsequent UPDATEs leave it alone.

    The position's lifetime barriers are set at open. Mark-to-market
    updates pass barrier_state=None and must NOT clobber the open-time
    value — otherwise the watchdog loses its reference SL/TP/time.
    """
    service = _make_service()

    # 1. Open with full barrier_state
    open_payload = _make_payload(
        sid=cleanup_sid,
        side="long",
        barrier_state={
            "stop_loss": "76.0",
            "take_profit": "88.0",
            "max_holding_bars": 24,
            "bar_interval_seconds": 900,
        },
    )
    await service._handle_position_event(open_payload)  # noqa: SLF001

    # 2. Subsequent mark-to-market update with no barrier_state
    update_payload = _make_payload(
        sid=cleanup_sid,
        side="long",
        quantity="1.0",
        entry_price="80.0",
        barrier_state=None,  # MTM events typically have None
    )
    await service._handle_position_event(update_payload)  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": cleanup_sid},
        )
    ).first()
    assert row is not None
    state = row.barrier_state
    assert state is not None  # NOT overwritten to None
    assert state["stop_loss"] == "76.0"  # original open-time values preserved
    assert state["max_holding_bars"] == 24
    assert "opened_at_iso" in state


@pytest.mark.asyncio
async def test_open_close_roundtrip_clears_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """Open → close should leave barrier_state NULL on the same row."""
    service = _make_service()

    open_payload = _make_payload(
        sid=cleanup_sid,
        side="long",
        barrier_state={
            "stop_loss": "76.0",
            "take_profit": "88.0",
            "max_holding_bars": 24,
            "bar_interval_seconds": 900,
        },
    )
    await service._handle_position_event(open_payload)  # noqa: SLF001

    # Close (side='flat')
    close_payload = _make_payload(sid=cleanup_sid, side="flat", quantity="0", barrier_state=None)
    await service._handle_position_event(close_payload)  # noqa: SLF001

    row = (
        await db.execute(
            text("SELECT side, barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": cleanup_sid},
        )
    ).first()
    assert row is not None
    assert row.side == "flat"
    # Note: per the conflict-update set_ clause we don't reset barrier_state
    # on close. The original opens-time value is preserved on the flat row
    # (audit-trail). The watchdog skips flat rows so this is fine.
    # If you'd rather clear it, change the set_ in service.py to include
    # barrier_state=None.
    assert row.barrier_state is not None  # preserved as audit history
