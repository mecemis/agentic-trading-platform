"""Integration tests for ``reconcile_to_exchange`` — the internal-state
recovery primitive that sets canonical ``portfolio.positions`` +
``portfolio.balances`` to MATCH a provided exchange snapshot, WITHOUT
placing any trade.

Motivation: 2026-06-29 incident — the live testnet book was halted for
27 days because canonical ``portfolio.positions`` held a phantom
SOL-USDT short that did not exist on the (flat) exchange, fail-closing
the reconciliation gate. Existing tools couldn't fix it safely:
``close_strategy_position`` trades + excludes live; ``reset_portfolio``
resets to 100k and is barred from clearing live positions. This primitive
adopts exchange truth: safe by construction (it eliminates divergence,
never creates it). Paper-first: exercised here on synthetic test envs.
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
async def env(db: AsyncSession) -> AsyncIterator[str]:
    name = f"recon-{uuid4().hex[:8]}"
    yield name
    await db.execute(text("DELETE FROM portfolio.positions WHERE environment = :e"), {"e": name})
    await db.execute(text("DELETE FROM portfolio.balances WHERE environment = :e"), {"e": name})
    await db.execute(text("DELETE FROM portfolio.position_checkpoints WHERE environment = :e"), {"e": name})
    await db.commit()


def _make_service():
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    return PortfolioStateService(settings=PortfolioStateSettings())


async def _seed_position(db: AsyncSession, env: str, symbol: str, side: str, qty: float, sid: str) -> None:
    await db.execute(
        text(
            """
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, realized_pnl, barrier_state, opened_at, updated_at)
            VALUES (:e, :sym, :sid, :side, :qty, 79.53, 80.0, 12.5, 3.0,
                    '{"stop_loss": "85"}'::jsonb, NOW(), NOW())
            """
        ),
        {"e": env, "sym": symbol, "sid": sid, "side": side, "qty": qty},
    )


async def _seed_balance(db: AsyncSession, env: str, equity: float) -> None:
    await db.execute(
        text(
            """
            INSERT INTO portfolio.balances
              (environment, total_equity, available_balance, margin_used,
               unrealized_pnl, realized_pnl_today, peak_equity, updated_at)
            VALUES (:e, :eq, :eq, 200, 184.63, 0, :eq, NOW())
            """
        ),
        {"e": env, "eq": equity},
    )


@pytest.mark.integration
async def test_flattens_position_absent_on_exchange(db: AsyncSession, env: str) -> None:
    """The exact incident: internal SOL short, exchange flat → position flattened, balance = exchange."""
    sid = f"example-tsmom-sol-{uuid4().hex[:6]}"
    await _seed_position(db, env, "SOL-USDT", "short", 6.33, sid)
    await _seed_balance(db, env, 5184.63)
    await db.commit()

    svc = _make_service()
    result = await svc.reconcile_to_exchange(
        env, total_equity=5000.0, available_balance=5000.0, exchange_positions=[], reason="incident-2026-06-29"
    )

    assert result["flattened"] == 1
    row = (
        await db.execute(
            text(
                "SELECT side, quantity, unrealized_pnl, barrier_state FROM portfolio.positions "
                "WHERE environment=:e AND symbol='SOL-USDT'"
            ),
            {"e": env},
        )
    ).one()
    assert row.side == "flat"
    assert float(row.quantity) == 0.0
    assert float(row.unrealized_pnl) == 0.0
    assert row.barrier_state is None

    bal = (
        await db.execute(
            text(
                "SELECT total_equity, available_balance, margin_used, unrealized_pnl "
                "FROM portfolio.balances WHERE environment=:e"
            ),
            {"e": env},
        )
    ).one()
    assert float(bal.total_equity) == 5000.0
    assert float(bal.available_balance) == 5000.0
    assert float(bal.margin_used) == 0.0
    assert float(bal.unrealized_pnl) == 0.0


@pytest.mark.integration
async def test_syncs_matching_position_quantity(db: AsyncSession, env: str) -> None:
    """Exchange still holds the symbol but at a different qty → internal corrected to exchange, not flattened."""
    sid = f"s-{uuid4().hex[:6]}"
    await _seed_position(db, env, "SOL-USDT", "short", 6.33, sid)
    await _seed_balance(db, env, 5184.63)
    await db.commit()

    svc = _make_service()
    result = await svc.reconcile_to_exchange(
        env,
        total_equity=5000.0,
        available_balance=4800.0,
        exchange_positions=[{"symbol": "SOL-USDT", "side": "short", "quantity": 4.0, "avg_entry_price": 79.53}],
    )

    assert result["synced"] == 1 and result["flattened"] == 0
    row = (
        await db.execute(
            text("SELECT side, quantity FROM portfolio.positions WHERE environment=:e AND symbol='SOL-USDT'"),
            {"e": env},
        )
    ).one()
    assert row.side == "short"
    assert float(row.quantity) == 4.0


@pytest.mark.integration
async def test_only_affects_target_env(db: AsyncSession, env: str) -> None:
    """Reconciling one env must not touch another env's rows."""
    other = f"other-{uuid4().hex[:8]}"
    sid = f"s-{uuid4().hex[:6]}"
    try:
        await _seed_position(db, env, "SOL-USDT", "short", 6.33, sid)
        await _seed_position(db, other, "BTC-USDT", "long", 1.0, sid)
        await db.commit()

        svc = _make_service()
        await svc.reconcile_to_exchange(env, total_equity=5000.0, available_balance=5000.0, exchange_positions=[])

        other_row = (
            await db.execute(
                text("SELECT side, quantity FROM portfolio.positions WHERE environment=:e AND symbol='BTC-USDT'"),
                {"e": other},
            )
        ).one()
        assert other_row.side == "long"
        assert float(other_row.quantity) == 1.0
    finally:
        await db.execute(text("DELETE FROM portfolio.positions WHERE environment=:e"), {"e": other})
        await db.commit()


@pytest.mark.integration
async def test_idempotent(db: AsyncSession, env: str) -> None:
    """Running twice yields the same state; second run flattens nothing."""
    sid = f"s-{uuid4().hex[:6]}"
    await _seed_position(db, env, "SOL-USDT", "short", 6.33, sid)
    await _seed_balance(db, env, 5184.63)
    await db.commit()

    svc = _make_service()
    first = await svc.reconcile_to_exchange(env, total_equity=5000.0, available_balance=5000.0, exchange_positions=[])
    second = await svc.reconcile_to_exchange(env, total_equity=5000.0, available_balance=5000.0, exchange_positions=[])

    assert first["flattened"] == 1
    assert second["flattened"] == 0
    bal = (await db.execute(text("SELECT total_equity FROM portfolio.balances WHERE environment=:e"), {"e": env})).one()
    assert float(bal.total_equity) == 5000.0


@pytest.mark.integration
async def test_exchange_position_attributed_to_single_owner_not_replicated(db: AsyncSession, env: str) -> None:
    """RCA 2026-06-30: a symbol with multiple per-strategy rows must NOT have the
    exchange position replicated to every row (that 5x-over-stated a BTC short).
    The position goes to the most-recently-updated (active) row; the rest flatten,
    so the per-symbol aggregate equals the exchange."""
    for sid, ago in [("strat-a", "2 hours"), ("strat-b", "1 hour"), ("strat-c", "1 minute")]:
        await db.execute(
            text(
                "INSERT INTO portfolio.positions (environment,symbol,strategy_id,side,quantity,"
                "avg_entry_price,current_price,unrealized_pnl,realized_pnl,opened_at,updated_at) "
                f"VALUES (:e,'SOL-USDT',:sid,'flat',0,0,0,0,0,NOW()-INTERVAL '{ago}',NOW()-INTERVAL '{ago}')"
            ),
            {"e": env, "sid": sid},
        )
    await db.commit()

    svc = _make_service()
    result = await svc.reconcile_to_exchange(
        env,
        total_equity=5000.0,
        available_balance=5000.0,
        exchange_positions=[{"symbol": "SOL-USDT", "side": "short", "quantity": 5.0, "avg_entry_price": 79.5}],
    )

    rows = (
        await db.execute(
            text(
                "SELECT strategy_id, side, quantity FROM portfolio.positions WHERE environment=:e AND symbol='SOL-USDT'"
            ),
            {"e": env},
        )
    ).all()
    owners = [(r.strategy_id, r.side, float(r.quantity)) for r in rows]
    short_rows = [o for o in owners if o[1] == "short"]
    assert result["synced"] == 1  # exactly one row took the position
    assert len(short_rows) == 1 and short_rows[0][0] == "strat-c" and short_rows[0][2] == 5.0
    assert sum(o[2] for o in owners) == 5.0  # aggregate matches exchange, NOT 15.0


@pytest.mark.integration
async def test_reconcile_writes_position_checkpoint(db: AsyncSession, env: str) -> None:
    """reconcile_to_exchange writes a per-position checkpoint (exchange truth +
    as_of) so an execution-side aggregator anchors to it and replays only newer fills —
    the fix for the full-history-replay drift (RCA 2026-06-30: SOL history short
    5.39 vs exchange long 6.89)."""
    sid = f"example-tsmom-sol-{uuid4().hex[:6]}"
    await _seed_position(db, env, "SOL-USDT", "short", 5.39, sid)
    await _seed_balance(db, env, 5000.0)
    await db.commit()

    svc = _make_service()
    await svc.reconcile_to_exchange(
        env,
        total_equity=5000.0,
        available_balance=5000.0,
        exchange_positions=[{"symbol": "SOL-USDT", "side": "long", "quantity": 6.89, "avg_entry_price": 72.69}],
    )

    ckpt = (
        await db.execute(
            text(
                "SELECT side, quantity, avg_entry_price, source, as_of "
                "FROM portfolio.position_checkpoints WHERE environment=:e AND symbol='SOL-USDT' AND strategy_id=:s"
            ),
            {"e": env, "s": sid},
        )
    ).one()
    assert ckpt.side == "long"
    assert float(ckpt.quantity) == 6.89
    assert float(ckpt.avg_entry_price) == 72.69
    assert ckpt.source == "reconcile"
    assert ckpt.as_of is not None


@pytest.mark.integration
async def test_refresh_checkpoints_writes_periodic(db: AsyncSession, env: str) -> None:
    """refresh_checkpoints (self-healing) re-anchors checkpoints to the CURRENT
    positions with source='periodic' — called by an exchange reconciler on clean
    cycles so the aggregator replay window stays short."""
    sid = f"example-tsmom-sol-{uuid4().hex[:6]}"
    await _seed_position(db, env, "SOL-USDT", "long", 6.89, sid)
    await db.commit()

    svc = _make_service()
    result = await svc.refresh_checkpoints(env, symbols=["SOL-USDT"])
    assert result["refreshed"] == 1

    ckpt = (
        await db.execute(
            text(
                "SELECT side, quantity, source FROM portfolio.position_checkpoints "
                "WHERE environment=:e AND symbol='SOL-USDT' AND strategy_id=:s"
            ),
            {"e": env, "s": sid},
        )
    ).one()
    assert ckpt.side == "long"
    assert float(ckpt.quantity) == 6.89
    assert ckpt.source == "periodic"
