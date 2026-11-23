"""Durability tests for the paper-execution persistence path.

These tests prove that paper-execution state — orders, positions,
balances — survives a fresh SQLAlchemy engine. That is the core
property we need for long-running paper validation: the service can
crash, be redeployed, or simply be restarted, and the last-known
paper portfolio state is still there on reconnect.

Running locally::

    docker-compose up -d postgres
    make migrate
    uv run pytest -m integration tests/integration/paper_execution_svc/

If the required tables aren't present the tests skip rather than fail,
so this module is safe to run alongside the unit suite.

The tests operate against the real ``trading.paper_balances``,
``trading.paper_orders``, and ``trading.paper_positions`` tables
created by Alembic migration ``0003_mvp_service_tables``. A symbol
prefix scopes the rows we insert so clean-up never touches unrelated
data.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from paper_execution_svc.fill_simulator import SimulatedFill
from paper_execution_svc.position_manager import PaperPositionManager
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from platform_config import close_db, init_db
from platform_models.venue import VENUE_BINANCE_GLOBAL_PERP

pytestmark = pytest.mark.integration

# Scoping prefix — all test orders/positions use this symbol prefix so
# our delete step never touches rows that aren't ours.
_TEST_SYMBOL_PREFIX = "ITEST_"
_TEST_STRATEGY_PREFIX = "itest_strategy_"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    """Async engine against the integration DB.

    Skips the test if the paper-execution tables are missing — this
    matches the behaviour we want when a developer runs the full
    ``tests/`` suite without having booted docker-compose.
    """
    eng = create_async_engine(database_url, pool_size=2, max_overflow=2)
    try:
        async with eng.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'trading' "
                    "AND table_name = 'paper_balances'"
                )
            )
            if result.first() is None:
                pytest.skip("trading.paper_balances missing; run `make migrate` to apply 0003_mvp_service_tables")
    except Exception as exc:  # pragma: no cover - skip path
        await eng.dispose()
        pytest.skip(f"Postgres not reachable: {exc}")

    try:
        yield eng
    finally:
        await eng.dispose()


@pytest.fixture()
async def initialized_db(database_url: str) -> AsyncIterator[None]:
    """Wire ``platform_config.get_session`` to the real DB for the test.

    ``PaperPositionManager`` reaches its DB through ``get_session``
    which reads from the process-global engine. We install and tear
    down that engine around each test so it can't leak into the next.
    """
    init_db(database_url)
    try:
        yield
    finally:
        await close_db()


@pytest.fixture()
async def clean_tables(
    engine: AsyncEngine,
) -> AsyncIterator[None]:
    """Remove test-owned rows before and after each test.

    Uses the symbol/strategy prefix as the scoping key so we never
    touch real data. Positions and orders are scoped by symbol; we
    also scrub any ``paper_balances`` row left behind by the test
    (there is only one row per environment, so we effectively reset
    the balance to ``None`` and let the service recreate it).
    """
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM trading.paper_positions WHERE symbol LIKE :sym OR strategy_id LIKE :strat"),
            {"sym": f"{_TEST_SYMBOL_PREFIX}%", "strat": f"{_TEST_STRATEGY_PREFIX}%"},
        )
        await session.execute(
            text("DELETE FROM trading.paper_orders WHERE symbol LIKE :sym OR strategy_id LIKE :strat"),
            {"sym": f"{_TEST_SYMBOL_PREFIX}%", "strat": f"{_TEST_STRATEGY_PREFIX}%"},
        )
        # Balance is keyed by environment, not symbol — purge the
        # 'paper' row so each test starts from the canonical
        # get-or-create state. This is safe because integration tests
        # run against the local dev DB with no concurrent paper
        # trading activity.
        await session.execute(text("DELETE FROM trading.paper_balances WHERE environment = 'paper'"))
        await session.commit()
    yield
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM trading.paper_positions WHERE symbol LIKE :sym OR strategy_id LIKE :strat"),
            {"sym": f"{_TEST_SYMBOL_PREFIX}%", "strat": f"{_TEST_STRATEGY_PREFIX}%"},
        )
        await session.execute(
            text("DELETE FROM trading.paper_orders WHERE symbol LIKE :sym OR strategy_id LIKE :strat"),
            {"sym": f"{_TEST_SYMBOL_PREFIX}%", "strat": f"{_TEST_STRATEGY_PREFIX}%"},
        )
        await session.execute(text("DELETE FROM trading.paper_balances WHERE environment = 'paper'"))
        await session.commit()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fill(price: Decimal, qty: Decimal, fee: Decimal | None = None) -> SimulatedFill:
    return SimulatedFill(
        fill_price=price,
        quantity=qty,
        fee=fee if fee is not None else (price * qty * Decimal("0.001")),
        fee_currency="USDT",
        slippage_bps=Decimal("1"),
        latency_ms=25,
    )


def _unique_symbol(base: str = "BTCUSDT") -> str:
    return f"{_TEST_SYMBOL_PREFIX}{base}_{uuid.uuid4().hex[:6]}"


def _unique_strategy() -> str:
    return f"{_TEST_STRATEGY_PREFIX}{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_balance_is_created_and_persists(initialized_db: None, clean_tables: None, database_url: str) -> None:
    """The paper balance row is created on first use and survives a restart."""
    mgr = PaperPositionManager()
    b1 = await mgr.get_or_create_balance()
    assert b1.environment == "paper"
    assert b1.total_equity == Decimal("100000.00000000")
    assert b1.available_balance == Decimal("100000.00000000")

    # Simulate a process restart by disposing the current engine and
    # opening a fresh one against the same database.
    await close_db()
    init_db(database_url)

    mgr_b = PaperPositionManager()
    b2 = await mgr_b.get_or_create_balance()
    assert b2.id == b1.id
    assert b2.environment == "paper"
    assert b2.total_equity == b1.total_equity


@pytest.mark.asyncio
async def test_pending_order_persists_across_engine_recycle(
    initialized_db: None, clean_tables: None, database_url: str
) -> None:
    """A pending order persists even when we dispose + reopen the engine."""
    mgr = PaperPositionManager()
    await mgr.get_or_create_balance()

    symbol = _unique_symbol()
    strategy = _unique_strategy()
    order_id = f"paper-{uuid.uuid4().hex[:16]}"
    order = await mgr.create_pending_order(
        order_id=order_id,
        intent_id=f"intent-{uuid.uuid4().hex[:10]}",
        symbol=symbol,
        side="buy",
        order_type="market",
        quantity=Decimal("0.5"),
        price=Decimal("65000"),
        strategy_id=strategy,
        venue=VENUE_BINANCE_GLOBAL_PERP,
    )
    assert order.status == "pending"
    assert order.filled_quantity == Decimal("0")

    # Close the engine, reopen, verify the order is still there.
    await close_db()
    init_db(database_url)

    from paper_execution_svc.models import PaperOrder
    from sqlalchemy import select

    from platform_config import get_session

    async with get_session() as session:
        result = await session.execute(select(PaperOrder).where(PaperOrder.order_id == order_id))
        reloaded = result.scalar_one()

    assert reloaded.order_id == order_id
    assert reloaded.symbol == symbol
    assert reloaded.strategy_id == strategy
    assert reloaded.side == "buy"
    assert reloaded.quantity == Decimal("0.50000000")
    assert reloaded.price == Decimal("65000.00000000")
    assert reloaded.status == "pending"


@pytest.mark.asyncio
async def test_fill_applies_atomically_and_persists(
    initialized_db: None, clean_tables: None, database_url: str
) -> None:
    """Filling an order atomically updates order + position + balance, and all survive engine recycle."""
    mgr = PaperPositionManager()
    await mgr.get_or_create_balance()

    symbol = _unique_symbol()
    strategy = _unique_strategy()
    order_id = f"paper-{uuid.uuid4().hex[:16]}"
    order = await mgr.create_pending_order(
        order_id=order_id,
        intent_id=f"intent-{uuid.uuid4().hex[:10]}",
        symbol=symbol,
        side="buy",
        order_type="market",
        quantity=Decimal("0.5"),
        price=Decimal("65000"),
        strategy_id=strategy,
        venue=VENUE_BINANCE_GLOBAL_PERP,
    )

    fill = _fill(price=Decimal("65010"), qty=Decimal("0.5"), fee=Decimal("32.505"))
    flipped, position, balance, _events = await mgr.apply_fill_to_order(
        order_id=order.order_id,
        fill=fill,
    )

    # In-session values
    assert flipped.status == "filled"
    assert flipped.filled_quantity == Decimal("0.5")
    assert flipped.avg_fill_price == Decimal("65010")
    assert position.side == "long"
    assert position.quantity == Decimal("0.5")
    assert position.avg_entry_price == Decimal("65010")
    # Available balance = 100_000 - 0.5 * 65010 - 32.505 = 67_462.495
    assert balance.available_balance == Decimal("67462.495")
    # Total equity = available + notional (0.5 * 65010) = 99_967.495
    assert balance.total_equity == Decimal("99967.495")

    # ---- Engine recycle: dispose + reopen ----
    await close_db()
    init_db(database_url)

    from paper_execution_svc.models import (
        PaperBalance,
        PaperOrder,
        PaperPosition,
    )
    from sqlalchemy import select

    from platform_config import get_session

    async with get_session() as session:
        order_row = (await session.execute(select(PaperOrder).where(PaperOrder.order_id == order_id))).scalar_one()
        position_row = (
            await session.execute(
                select(PaperPosition).where(PaperPosition.symbol == symbol).where(PaperPosition.strategy_id == strategy)
            )
        ).scalar_one()
        balance_row = (
            await session.execute(select(PaperBalance).where(PaperBalance.environment == "paper"))
        ).scalar_one()

    # Order
    assert order_row.status == "filled"
    assert order_row.filled_quantity == Decimal("0.50000000")
    assert order_row.avg_fill_price == Decimal("65010.00000000")
    assert order_row.fee == Decimal("32.50500000")
    assert order_row.slippage_bps == Decimal("1.0000")
    assert order_row.latency_ms == 25

    # Position
    assert position_row.side == "long"
    assert position_row.quantity == Decimal("0.50000000")
    assert position_row.avg_entry_price == Decimal("65010.00000000")
    assert position_row.current_price == Decimal("65010.00000000")
    assert position_row.realized_pnl == Decimal("0.00000000")

    # Balance
    assert balance_row.available_balance == Decimal("67462.49500000")
    assert balance_row.total_equity == Decimal("99967.49500000")
    assert balance_row.peak_equity == Decimal("100000.00000000")


@pytest.mark.asyncio
async def test_multi_fill_trajectory_persists(initialized_db: None, clean_tables: None, database_url: str) -> None:
    """An open → close trajectory persists with correct realized PnL after a restart."""
    mgr = PaperPositionManager()
    await mgr.get_or_create_balance()

    symbol = _unique_symbol()
    strategy = _unique_strategy()

    # Open a long at 65000
    open_id = f"paper-{uuid.uuid4().hex[:16]}"
    await mgr.create_pending_order(
        order_id=open_id,
        intent_id=f"intent-{uuid.uuid4().hex[:10]}",
        symbol=symbol,
        side="buy",
        order_type="market",
        quantity=Decimal("1.0"),
        price=Decimal("65000"),
        strategy_id=strategy,
        venue=VENUE_BINANCE_GLOBAL_PERP,
    )
    await mgr.apply_fill_to_order(
        order_id=open_id,
        fill=_fill(price=Decimal("65000"), qty=Decimal("1.0"), fee=Decimal("65")),
    )

    # Close the long at 66000 (realized pnl = (66000 - 65000) * 1.0 = 1000)
    close_id = f"paper-{uuid.uuid4().hex[:16]}"
    await mgr.create_pending_order(
        order_id=close_id,
        intent_id=f"intent-{uuid.uuid4().hex[:10]}",
        symbol=symbol,
        side="sell",
        order_type="market",
        quantity=Decimal("1.0"),
        price=Decimal("66000"),
        strategy_id=strategy,
        venue=VENUE_BINANCE_GLOBAL_PERP,
    )
    await mgr.apply_fill_to_order(
        order_id=close_id,
        fill=_fill(price=Decimal("66000"), qty=Decimal("1.0"), fee=Decimal("66")),
    )

    # ---- Engine recycle ----
    await close_db()
    init_db(database_url)

    from paper_execution_svc.models import PaperBalance, PaperPosition
    from sqlalchemy import select

    from platform_config import get_session

    async with get_session() as session:
        position_row = (
            await session.execute(
                select(PaperPosition).where(PaperPosition.symbol == symbol).where(PaperPosition.strategy_id == strategy)
            )
        ).scalar_one()
        balance_row = (
            await session.execute(select(PaperBalance).where(PaperBalance.environment == "paper"))
        ).scalar_one()

    # Position was closed: side flat, quantity 0, realized_pnl == 1000
    assert position_row.side == "flat"
    assert position_row.quantity == Decimal("0.00000000")
    assert position_row.realized_pnl == Decimal("1000.00000000")

    # Balance:
    # start 100000
    # open: -1.0 * 65000 - 65 = -65065  → 34935
    # close: +1.0 * 66000 - 66 = +65934 → 100869
    # realized_pnl_today += 1000
    assert balance_row.available_balance == Decimal("100869.00000000")
    assert balance_row.total_equity == Decimal("100869.00000000")
    assert balance_row.realized_pnl_today == Decimal("1000.00000000")
    assert balance_row.peak_equity == Decimal("100869.00000000")


@pytest.mark.asyncio
async def test_fill_rollback_leaves_no_partial_state(
    initialized_db: None, clean_tables: None, database_url: str
) -> None:
    """If ``apply_fill_to_order`` raises, no partial state leaks into Postgres.

    We force a failure by passing an unknown ``order_id``. The atomic
    method must raise without leaving a half-filled position/balance.
    """
    mgr = PaperPositionManager()
    await mgr.get_or_create_balance()

    pre_count_symbol = f"{_TEST_SYMBOL_PREFIX}NOEXIST"

    with pytest.raises(Exception):  # NoResultFound for unknown order
        await mgr.apply_fill_to_order(
            order_id=f"does-not-exist-{uuid.uuid4().hex}",
            fill=_fill(price=Decimal("1"), qty=Decimal("1"), fee=Decimal("0")),
        )

    # No position created for a phantom order
    from paper_execution_svc.models import PaperPosition
    from sqlalchemy import select

    from platform_config import get_session

    async with get_session() as session:
        result = await session.execute(select(PaperPosition).where(PaperPosition.symbol == pre_count_symbol))
        assert result.first() is None

    # Balance is still at the untouched initial state
    balance = await mgr.get_or_create_balance()
    assert balance.available_balance == Decimal("100000.00000000")
    assert balance.total_equity == Decimal("100000.00000000")
