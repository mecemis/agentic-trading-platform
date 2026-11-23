"""Unit tests for the paper-execution store abstractions.

Covers:
- Protocol conformance for both store implementations.
- The accounting contract of ``InMemoryPaperPositionManager`` —
  opening a position, partial close, full close, realized PnL.
- The explicit non-durability contract: state is lost when the
  in-memory store is replaced by a fresh instance.
- The fallback switchover in ``PaperExecutionService.start()`` when
  the durable store is unavailable and the fallback flag is set.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from paper_execution_svc import service as service_module
from paper_execution_svc.config import PaperExecutionSettings
from paper_execution_svc.fill_simulator import SimulatedFill
from paper_execution_svc.position_manager import PaperPositionManager
from paper_execution_svc.repository import (
    InMemoryPaperPositionManager,
    PaperExecutionStore,
)
from paper_execution_svc.service import PaperExecutionService

pytestmark = pytest.mark.unit


def _fill(
    price: Decimal,
    qty: Decimal,
    fee: Decimal = Decimal("0"),
    slippage_bps: Decimal = Decimal("1"),
) -> SimulatedFill:
    return SimulatedFill(
        fill_price=price,
        quantity=qty,
        fee=fee,
        fee_currency="USDT",
        slippage_bps=slippage_bps,
        latency_ms=10,
    )


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------


def test_postgres_impl_satisfies_protocol() -> None:
    mgr = PaperPositionManager()
    assert isinstance(mgr, PaperExecutionStore)
    assert mgr.is_durable is True


def test_in_memory_impl_satisfies_protocol() -> None:
    mgr = InMemoryPaperPositionManager()
    assert isinstance(mgr, PaperExecutionStore)
    assert mgr.is_durable is False


# ---------------------------------------------------------------------------
# In-memory accounting behaviour (mirrors the Postgres impl)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_in_memory_balance_initializes_to_100k() -> None:
    mgr = InMemoryPaperPositionManager()
    b = await mgr.get_or_create_balance()
    assert b.environment == "paper"
    assert b.total_equity == Decimal("100000.00000000")
    assert b.available_balance == Decimal("100000.00000000")
    assert b.peak_equity == Decimal("100000.00000000")


@pytest.mark.asyncio
async def test_in_memory_opens_long_and_updates_balance() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()

    order = await mgr.create_pending_order(
        order_id="test-open",
        intent_id="intent-open",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("0.5"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    assert order.status == "pending"

    flipped, position, balance, events = await mgr.apply_fill_to_order(
        order_id="test-open",
        fill=_fill(price=Decimal("100"), qty=Decimal("0.5"), fee=Decimal("1")),
    )

    assert flipped.status == "filled"
    assert flipped.filled_quantity == Decimal("0.5")
    assert flipped.avg_fill_price == Decimal("100")
    # No build_events callback supplied → no outbox events returned.
    assert events == ()

    assert position.side == "long"
    assert position.quantity == Decimal("0.5")
    assert position.avg_entry_price == Decimal("100")

    # balance: 100_000 - 0.5 * 100 - 1 = 99_949
    assert balance.available_balance == Decimal("99949")
    # total_equity = available + position notional = 99_949 + 50 = 99_999
    assert balance.total_equity == Decimal("99999")


@pytest.mark.asyncio
async def test_in_memory_closes_position_realizes_pnl() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()

    # Open long @ 100, qty 1
    await mgr.create_pending_order(
        order_id="o1",
        intent_id="i1",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    await mgr.apply_fill_to_order("o1", _fill(price=Decimal("100"), qty=Decimal("1"), fee=Decimal("1")))

    # Close long @ 110, qty 1
    await mgr.create_pending_order(
        order_id="o2",
        intent_id="i2",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="sell",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("110"),
        strategy_id="strat-1",
    )
    _flipped, position, balance, _events = await mgr.apply_fill_to_order(
        "o2", _fill(price=Decimal("110"), qty=Decimal("1"), fee=Decimal("1.1"))
    )

    # Position fully closed — flat with realized PnL = (110 - 100) * 1 = 10
    assert position.side == "flat"
    assert position.quantity == Decimal("0")
    assert position.realized_pnl == Decimal("10")

    # Balance:
    # start 100_000
    # open: -100 - 1 = -101 → 99_899
    # close: +110 - 1.1 = +108.9 → 100_007.9
    assert balance.available_balance == Decimal("100007.9")
    assert balance.total_equity == Decimal("100007.9")
    assert balance.realized_pnl_today == Decimal("10")
    assert balance.peak_equity == Decimal("100007.9")


@pytest.mark.asyncio
async def test_in_memory_short_then_cover_realizes_pnl() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()

    await mgr.create_pending_order(
        order_id="o1",
        intent_id="i1",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="sell",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    await mgr.apply_fill_to_order("o1", _fill(price=Decimal("100"), qty=Decimal("1")))

    await mgr.create_pending_order(
        order_id="o2",
        intent_id="i2",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("90"),
        strategy_id="strat-1",
    )
    _flipped, position, _balance, _events = await mgr.apply_fill_to_order(
        "o2", _fill(price=Decimal("90"), qty=Decimal("1"))
    )

    # Short entered at 100, covered at 90 → realized PnL = (100 - 90) * 1 = 10
    assert position.side == "flat"
    assert position.realized_pnl == Decimal("10")


@pytest.mark.asyncio
async def test_in_memory_state_is_lost_when_instance_is_replaced() -> None:
    """Document the non-durability contract: a new instance = fresh state."""
    mgr1 = InMemoryPaperPositionManager()
    await mgr1.get_or_create_balance()
    await mgr1.create_pending_order(
        order_id="o1",
        intent_id="i1",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("0.1"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    await mgr1.apply_fill_to_order("o1", _fill(price=Decimal("100"), qty=Decimal("0.1")))
    positions_before = await mgr1.get_positions()
    assert len(positions_before) == 1

    # Simulate a process restart by dropping mgr1 and creating a fresh
    # in-memory manager. No shared persistent backing store → state is gone.
    mgr2 = InMemoryPaperPositionManager()
    positions_after = await mgr2.get_positions()
    assert positions_after == []

    # And the balance has rewound to the pristine initial state.
    b = await mgr2.get_or_create_balance()
    assert b.total_equity == Decimal("100000.00000000")


@pytest.mark.asyncio
async def test_in_memory_portfolio_summary_shape() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()
    await mgr.create_pending_order(
        order_id="o1",
        intent_id="i1",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    await mgr.apply_fill_to_order("o1", _fill(price=Decimal("100"), qty=Decimal("1")))
    summary = await mgr.get_portfolio_summary()
    assert set(summary.keys()) == {
        "total_equity",
        "available_balance",
        "margin_used",
        "unrealized_pnl",
        "realized_pnl_today",
        "peak_equity",
        "drawdown_pct",
        "open_positions",
        "total_exposure",
        "positions",
    }
    assert summary["open_positions"] == 1
    assert summary["positions"][0]["symbol"] == "BTCUSDT"


@pytest.mark.asyncio
async def test_in_memory_reset_wipes_orders_positions_and_balance() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()
    await mgr.create_pending_order(
        order_id="o1",
        intent_id="i1",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    await mgr.apply_fill_to_order("o1", _fill(price=Decimal("100"), qty=Decimal("1")))

    balance = await mgr.reset_account()
    assert balance.total_equity == Decimal("100000.00000000")
    assert balance.available_balance == Decimal("100000.00000000")
    assert balance.realized_pnl_today == Decimal("0")

    # No open positions after reset
    assert await mgr.get_positions() == []


@pytest.mark.asyncio
async def test_apply_fill_to_unknown_order_raises() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()
    with pytest.raises(ValueError, match="Unknown order_id"):
        await mgr.apply_fill_to_order("does-not-exist", _fill(price=Decimal("1"), qty=Decimal("1")))


@pytest.mark.asyncio
async def test_duplicate_order_id_raises_in_memory() -> None:
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()
    await mgr.create_pending_order(
        order_id="dup",
        intent_id="i1",
        venue="binance-global-perp",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=Decimal("1"),
        price=Decimal("100"),
        strategy_id="strat-1",
    )
    with pytest.raises(ValueError, match="Duplicate order_id"):
        await mgr.create_pending_order(
            order_id="dup",
            intent_id="i2",
            venue="binance-global-perp",
            symbol="BTCUSDT",
            side="buy",
            order_type="market",
            quantity=Decimal("1"),
            price=Decimal("100"),
            strategy_id="strat-1",
        )


# ---------------------------------------------------------------------------
# Startup fallback wiring
# ---------------------------------------------------------------------------


class _FailingStore:
    """Store that raises on every read — simulates an unreachable DB."""

    is_durable: bool = True

    async def get_or_create_balance(self):  # pragma: no cover - exercised in test
        raise ConnectionError("DB unreachable (simulated)")

    async def create_pending_order(self, **kwargs):
        raise ConnectionError("unreachable")

    async def apply_fill_to_order(self, order_id, fill, *, build_events=None):
        raise ConnectionError("unreachable")

    async def get_positions(self):
        return []

    async def get_position_by_symbol(self, symbol):
        return []

    async def update_mark_prices(self, prices):
        pass

    async def get_portfolio_summary(self):
        return {}

    async def reset_account(self):
        raise ConnectionError("unreachable")


def _stub_nats(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Replace ``get_nats()`` in the service module with a no-op async bus.

    The fallback test must exercise ``PaperExecutionService.start()`` past
    the store swap — which then calls ``bus.subscribe(...)``. Without
    this stub, the real module-level NATS singleton is used and raises
    because ``connect()`` was never called.
    """
    bus = AsyncMock()
    bus.subscribe = AsyncMock()
    bus.close = AsyncMock()
    monkeypatch.setattr(service_module, "get_nats", lambda: bus)
    return bus


@pytest.mark.asyncio
async def test_service_falls_back_to_in_memory_when_flag_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When DB is unreachable AND fallback is enabled, service swaps to InMemory."""
    _stub_nats(monkeypatch)
    cfg = PaperExecutionSettings(enable_in_memory_fallback=True, auth_required=False)
    svc = PaperExecutionService(cfg, store=_FailingStore())

    # Start should succeed because fallback kicks in.
    await svc.start()
    assert isinstance(svc._store, InMemoryPaperPositionManager)
    # The in-memory store was actually initialised (balance row present).
    balance = await svc._store.get_or_create_balance()
    assert balance.total_equity == Decimal("100000.00000000")
    await svc.stop()


@pytest.mark.asyncio
async def test_service_fails_fast_when_fallback_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without fallback, a failing store propagates — explicit unsafe-state protection."""
    _stub_nats(monkeypatch)
    cfg = PaperExecutionSettings(enable_in_memory_fallback=False, auth_required=False)
    svc = PaperExecutionService(cfg, store=_FailingStore())

    with pytest.raises(ConnectionError, match="DB unreachable"):
        await svc.start()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_two_venues_hold_the_same_symbol_as_separate_positions() -> None:
    """The reason migration 0052 exists.

    Before it, paper positions were unique on (symbol, strategy_id), so a
    BTC-USDT position opened on Bybit and one opened on Binance UPDATED the same
    row — netting two exchanges into one. Paper's whole job is to rehearse the
    live book, and the live book has been venue-keyed since V3.
    """
    mgr = InMemoryPaperPositionManager()
    await mgr.get_or_create_balance()

    for venue, order_id in (("binance-global-perp", "o-binance"), ("bybit-perp", "o-bybit")):
        order = await mgr.create_pending_order(
            order_id=order_id,
            intent_id=f"i-{venue}",
            venue=venue,
            symbol="BTC-USDT",
            side="buy",
            order_type="market",
            quantity=Decimal("1"),
            price=Decimal("100"),
            strategy_id="strat-1",
        )
        await mgr.apply_fill_to_order(
            order_id=order.order_id,
            fill=_fill(price=Decimal("100"), qty=Decimal("1"), fee=Decimal("0")),
        )

    positions = await mgr.get_positions()
    by_venue = {p.venue: p for p in positions}
    assert set(by_venue) == {"binance-global-perp", "bybit-perp"}, "one row per venue, not one netted row"
    assert all(p.quantity == Decimal("1") for p in positions), "quantities must not have been summed together"
