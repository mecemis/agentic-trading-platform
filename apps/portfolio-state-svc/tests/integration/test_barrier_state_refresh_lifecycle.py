"""Integration tests pinning the barrier_state lifecycle in
``_handle_position_event``.

Regression target: the kill-and-resurrect loop momentum-btc-v2 hit on
2026-05-09 — a stale ``max_holding_bars=1`` synthetic backfill from
PR #127 cleanup survived across position cycles because the upsert
preserved barrier_state on conflict unconditionally. New opens for
that strategy_id inherited the synthetic barrier and immediately
breached it on the watchdog's next tick → close intent → close → new
open → cycle.

Contract pinned by these tests:

1. INSERT (no existing row): barrier_state stored as-is from the event.
2. OPEN AFTER CLOSE: existing row is flat, new open carries non-null
   barrier_state → barrier_state REPLACED with the fresh value.
   (This is the new behavior. Pre-fix: barrier_state preserved.)
3. MODIFY (already open, same direction, qty change): barrier_state
   PRESERVED. The original open-time value is canonical.
4. CLOSE: barrier_state PRESERVED for audit (event payload is None
   anyway, so nothing to overwrite with).
5. OPEN AFTER CLOSE WITH NULL BARRIERS: new open with NULL
   barrier_state → existing barrier_state CLEARED.

   This reverses the original contract, which preserved it to guard
   against "a partial event wiping barriers". That guard conflated two
   different things: a truncated event, and an open that genuinely has
   no barriers. There is no path where a fresh open legitimately means
   "keep the previous cycle's barriers" — the previous cycle is a
   different position, and the row is merely reused because it is keyed
   per (env, venue, symbol, strategy).

   The cost of the old reading, observed 2026-08-23: an operator placed
   a manual buy with no protection, the server correctly sent none, and
   the position came back carrying SL 72219.29 / TP 83622.33 / a 250 bps
   trailing stop from their previous trade on that pair — with the trail
   live and tracking the new position's high-water mark. Silently
   inheriting exits nobody set is worse than the hypothetical wipe.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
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
async def cleanup_sid(db: AsyncSession) -> AsyncIterator[str]:
    sid = f"barrier-lifecycle-{uuid4().hex[:8]}"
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


def _payload(
    *,
    sid: str,
    side: str,
    quantity: str = "1.0",
    barrier_state: dict[str, Any] | None = None,
    exit_method: str | None = None,
    trail_distance_bps: int | None = None,
) -> dict[str, Any]:
    return {
        "payload": {
            "position_id": uuid4().hex,
            "symbol": "BTC-USDT",
            "side": side,
            "quantity": quantity,
            "entry_price": "50000",
            "current_price": "50000",
            "unrealised_pnl": "0",
            "realised_pnl": "0",
            "strategy_id": sid,
            "environment": "paper",
            "barrier_state": barrier_state,
            "exit_method": exit_method,
            "trail_distance_bps": trail_distance_bps,
            "updated_at": datetime.now(UTC).isoformat(),
        }
    }


def _make_service():
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    return PortfolioStateService(settings=PortfolioStateSettings())


async def _read_barrier(db: AsyncSession, sid: str) -> dict[str, Any] | None:
    row = (
        await db.execute(
            text("SELECT barrier_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).one_or_none()
    return row.barrier_state if row else None


async def _read_trailing(db: AsyncSession, sid: str) -> dict[str, Any] | None:
    row = (
        await db.execute(
            text("SELECT trailing_stop_state FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).one_or_none()
    return row.trailing_stop_state if row else None


async def _read_opened_at(db: AsyncSession, sid: str):
    row = (
        await db.execute(
            text("SELECT opened_at FROM portfolio.positions WHERE strategy_id = :sid"),
            {"sid": sid},
        )
    ).one_or_none()
    return row.opened_at if row else None


@pytest.mark.integration
async def test_opened_at_resets_on_reopen_preserved_on_modify(db: AsyncSession, cleanup_sid: str) -> None:
    """``opened_at`` must track the CURRENT leg, not the first-ever open.

    Regression (2026-05-25): ``opened_at`` was omitted from the
    ``on_conflict_do_update`` set_, so it froze at the first open. The watchdog
    ``stale_position`` rule (age = now - opened_at vs ``max_position_age_hours``=168h)
    then fired on freshly-reopened positions whose column still read days old →
    kill-and-resurrect churn (tsmom SOL/BTC opening and closing within ~16s). This
    is the sister bug to the 2026-05-09 ``barrier_state`` carry, and gets the same
    conditional-refresh contract: reset on flat→open, preserve on modify/close.
    """
    sid = cleanup_sid
    svc = _make_service()

    # Open 1 → opened_at set.
    await svc._handle_position_event(_payload(sid=sid, side="long"))  # noqa: SLF001
    first = await _read_opened_at(db, sid)
    assert first is not None

    # Modify (open→open, qty change) → opened_at PRESERVED (canonical leg start).
    await svc._handle_position_event(_payload(sid=sid, side="long", quantity="2.0"))  # noqa: SLF001
    assert await _read_opened_at(db, sid) == first

    # Close → flat.
    await svc._handle_position_event(_payload(sid=sid, side="flat", quantity="0"))  # noqa: SLF001

    # Reopen (flat→open) → opened_at RESET to a fresh, later timestamp.
    await asyncio.sleep(0.01)
    await svc._handle_position_event(_payload(sid=sid, side="long"))  # noqa: SLF001
    reopened = await _read_opened_at(db, sid)
    assert reopened is not None
    assert reopened > first  # fresh leg start — NOT the frozen first-ever open


@pytest.mark.integration
async def test_open_after_close_refreshes_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """Regression test for the momentum-btc-v2 kill-and-resurrect loop.

    Scenario:
      1. Open with stale barrier (max_holding_bars=1, the synthetic backfill).
      2. Close.
      3. Open AGAIN with fresh barrier (max_holding_bars=48).
    Expected: persisted barrier_state has max_holding_bars=48, NOT 1.
    Pre-fix the persisted state stayed at 1 forever.
    """
    sid = cleanup_sid
    svc = _make_service()

    # Step 1: open with the stale synthetic barrier
    await svc._handle_position_event(  # noqa: SLF001
        _payload(
            sid=sid,
            side="long",
            barrier_state={
                "stop_loss": None,
                "take_profit": None,
                "max_holding_bars": 1,  # synthetic
                "bar_interval_seconds": 3600,
            },
        )
    )
    barrier = await _read_barrier(db, sid)
    assert barrier is not None
    assert barrier["max_holding_bars"] == 1

    # Step 2: close
    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="flat", quantity="0", barrier_state=None)
    )
    barrier = await _read_barrier(db, sid)
    # Close preserves existing barrier_state for audit.
    assert barrier is not None
    assert barrier["max_holding_bars"] == 1

    # Step 3: open AGAIN with fresh, correct barrier
    await svc._handle_position_event(  # noqa: SLF001
        _payload(
            sid=sid,
            side="long",
            barrier_state={
                "stop_loss": "49000",
                "take_profit": "52000",
                "max_holding_bars": 48,  # correct
                "bar_interval_seconds": 3600,
            },
        )
    )
    barrier = await _read_barrier(db, sid)
    # NEW barrier replaces the stale one. This is the fix.
    assert barrier is not None
    assert barrier["max_holding_bars"] == 48
    assert barrier["stop_loss"] == "49000"
    assert barrier["take_profit"] == "52000"


@pytest.mark.integration
async def test_modify_preserves_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """A modify event (side != flat, row already open) preserves
    barrier_state — the original open-time value is canonical."""
    sid = cleanup_sid
    svc = _make_service()

    await svc._handle_position_event(  # noqa: SLF001
        _payload(
            sid=sid,
            side="long",
            barrier_state={
                "stop_loss": "49000",
                "take_profit": "52000",
                "max_holding_bars": 48,
                "bar_interval_seconds": 3600,
            },
        )
    )
    original = await _read_barrier(db, sid)
    assert original is not None
    original_opened_at = original.get("opened_at_iso")

    # Modify event — same side, qty change, no barrier_state in payload
    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="long", quantity="2.0", barrier_state=None)
    )
    after = await _read_barrier(db, sid)
    assert after is not None
    assert after["stop_loss"] == "49000"
    assert after["max_holding_bars"] == 48
    assert after.get("opened_at_iso") == original_opened_at


@pytest.mark.integration
async def test_open_after_close_with_null_barrier_clears_existing(db: AsyncSession, cleanup_sid: str) -> None:
    """A fresh open with no barriers must not inherit the last cycle's.

    Reverses the original contract — see point 5 of the module docstring for
    why, and for what it cost in production.
    """
    sid = cleanup_sid
    svc = _make_service()

    await svc._handle_position_event(  # noqa: SLF001
        _payload(
            sid=sid,
            side="long",
            barrier_state={"stop_loss": "49000", "max_holding_bars": 48},
        )
    )
    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="flat", quantity="0", barrier_state=None)
    )

    # Reopen with NULL barriers
    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="long", barrier_state=None)
    )
    assert await _read_barrier(db, sid) is None


@pytest.mark.integration
async def test_open_after_close_with_null_trailing_clears_existing(db: AsyncSession, cleanup_sid: str) -> None:
    """Same for the trailing stop — the leak that surfaced the bug."""
    sid = cleanup_sid
    svc = _make_service()

    await svc._handle_position_event(  # noqa: SLF001
        _payload(
            sid=sid,
            side="long",
            barrier_state={"stop_loss": "49000"},
            exit_method="trailing_manual",
            trail_distance_bps=250,
        )
    )
    assert await _read_trailing(db, sid) is not None

    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="flat", quantity="0", barrier_state=None)
    )
    # Reopen with no protection at all.
    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="long", barrier_state=None)
    )

    assert await _read_trailing(db, sid) is None
    assert await _read_barrier(db, sid) is None


@pytest.mark.integration
async def test_close_preserves_barrier_state(db: AsyncSession, cleanup_sid: str) -> None:
    """Close event leaves barrier_state alone for audit."""
    sid = cleanup_sid
    svc = _make_service()

    barrier = {
        "stop_loss": "49000",
        "take_profit": "52000",
        "max_holding_bars": 48,
        "bar_interval_seconds": 3600,
    }
    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="long", barrier_state=barrier)
    )

    await svc._handle_position_event(  # noqa: SLF001
        _payload(sid=sid, side="flat", quantity="0", barrier_state=None)
    )

    persisted = await _read_barrier(db, sid)
    assert persisted is not None
    assert persisted["max_holding_bars"] == 48
    assert persisted["stop_loss"] == "49000"
