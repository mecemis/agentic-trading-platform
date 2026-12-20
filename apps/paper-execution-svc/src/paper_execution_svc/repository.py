"""Persistence contract for paper-execution state.

The durable implementation (:class:`PaperPositionManager`) writes
through ``platform_config.get_session`` to PostgreSQL tables defined by
Alembic migration ``0003_mvp_service_tables`` (schema: ``trading``).
State therefore survives service restarts and can support long-running
paper validation.

For local dev or unit testing where a PostgreSQL backend is not
available, :class:`InMemoryPaperPositionManager` provides a drop-in
replacement that stores state in Python dictionaries. *That state is
lost on process restart.* It is explicitly **not** safe for any
environment that claims durability guarantees — the attribute
``is_durable`` reports this.

Callers that require durable state should check::

    if not store.is_durable:
        raise RuntimeError(
            "paper-execution running with non-durable store; "
            "fills will not survive a restart"
        )

Outbox semantics
----------------

The durable store enqueues events into ``trading.paper_event_outbox``
in the same transaction as the state mutation — see
:meth:`PaperExecutionStore.create_pending_order` and
:meth:`PaperExecutionStore.apply_fill_to_order`. The in-memory store
cannot participate in a Postgres transaction and so has no outbox; it
returns events to the caller who is responsible for publishing them
directly (non-durable dev mode only).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from paper_execution_svc.fill_simulator import SimulatedFill
from paper_execution_svc.models import PaperBalance, PaperOrder, PaperPosition
from platform_config import get_clock
from platform_events.outbox import OutboxEvent
from platform_models.enums import OrderStatus
from platform_observability import get_logger

#: Callback supplied to :meth:`apply_fill_to_order` that, given the
#: post-fill order/position/balance, returns the events to enqueue in
#: the same transaction as the fill. Splitting this into a callback
#: rather than a pre-built list lets the caller attach the final
#: positional state (e.g. ``position.quantity``) to the payload.
BuildFillEvents = Callable[[PaperOrder, PaperPosition, PaperBalance], Sequence[OutboxEvent]]

logger = get_logger(__name__)

_INITIAL_EQUITY = Decimal("100000.00000000")
_ZERO = Decimal("0")


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class PaperExecutionStore(Protocol):
    """The write+read persistence contract consumed by the service.

    Implementations MUST guarantee that :meth:`apply_fill_to_order`
    commits the order-state flip **together with** the position and
    balance update *and* the outbox inserts as a single atomic unit.
    Partial writes leaking into persistent state on crash would break
    durability and the at-least-once delivery contract.

    Outbox integration
    ------------------

    The two mutating entry points accept optional event specifications:

    * :meth:`create_pending_order` takes an ``outbox_events`` sequence.
      Events are known at call time (the event just mirrors the input
      parameters plus the freshly-created order_id), so a plain list
      is the simplest API.
    * :meth:`apply_fill_to_order` takes a ``build_events`` callback
      because the event payloads reference the *post-fill* state
      (filled quantity, new position size, updated balance), which the
      caller can only compute after the store returns.

    The durable store enqueues these events in the same database
    transaction as the business state change. The non-durable in-memory
    store returns the events via the third element of
    :meth:`apply_fill_to_order`'s return tuple (or stores nothing for
    :meth:`create_pending_order` since the caller already has them).
    """

    #: True iff state persists across process restarts.
    is_durable: bool

    async def get_or_create_balance(self) -> PaperBalance: ...

    async def create_pending_order(
        self,
        *,
        order_id: str,
        intent_id: str,
        venue: str,
        symbol: str,
        side: str,
        order_type: str,
        quantity: Decimal,
        price: Decimal | None,
        strategy_id: str,
        outbox_events: Sequence[OutboxEvent] = (),
    ) -> PaperOrder: ...

    async def apply_fill_to_order(
        self,
        order_id: str,
        fill: SimulatedFill,
        *,
        build_events: BuildFillEvents | None = None,
    ) -> tuple[PaperOrder, PaperPosition, PaperBalance, Sequence[OutboxEvent]]: ...

    async def get_positions(self) -> list[PaperPosition]: ...

    async def get_position_by_symbol(self, symbol: str) -> list[PaperPosition]: ...

    async def update_mark_prices(self, prices: dict[str, Decimal]) -> None: ...

    async def get_portfolio_summary(self) -> dict[str, Any]: ...

    async def reset_account(self) -> PaperBalance: ...


# ---------------------------------------------------------------------------
# In-memory implementation (NON-DURABLE — explicit opt-in)
# ---------------------------------------------------------------------------


class InMemoryPaperPositionManager:
    """Non-durable paper-execution store for dev / unit tests.

    State lives in Python dictionaries and is **lost** on process exit.
    Any production or long-running deployment must use the
    PostgreSQL-backed :class:`PaperPositionManager` instead.

    The accounting logic mirrors :class:`PaperPositionManager` exactly
    — both reduce to the same pure functions on :class:`PaperPosition`
    and :class:`PaperBalance` fields — so unit tests that exercise
    this implementation exercise the same semantics that production
    sees.
    """

    is_durable: bool = False

    def __init__(self) -> None:
        self._balance: PaperBalance | None = None
        self._orders_by_id: dict[str, PaperOrder] = {}
        # Keyed by (symbol, strategy_id) — matches the unique
        # constraint uq_paper_pos_sym_strat on the table.
        self._positions: dict[tuple[str, str, str], PaperPosition] = {}  # (venue, symbol, strategy_id)
        # Single lock to serialize mutations. Postgres uses row-level
        # ``FOR UPDATE`` locking; we approximate by serializing all
        # writes, which is correct (if over-conservative) for an
        # in-process simulator.
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Order creation
    # ------------------------------------------------------------------

    async def create_pending_order(
        self,
        *,
        order_id: str,
        intent_id: str,
        venue: str,
        symbol: str,
        side: str,
        order_type: str,
        quantity: Decimal,
        price: Decimal | None,
        strategy_id: str,
        outbox_events: Sequence[OutboxEvent] = (),
    ) -> PaperOrder:
        # ``outbox_events`` is accepted for Protocol parity with the
        # durable store. The in-memory store has no Postgres transaction
        # to enqueue into — the caller retains the events and publishes
        # them directly after this returns. See
        # ``InMemoryPaperPositionManager.is_durable = False``.
        del outbox_events  # intentional: non-durable path
        async with self._lock:
            if order_id in self._orders_by_id:
                msg = f"Duplicate order_id: {order_id}"
                raise ValueError(msg)
            now = get_clock().now()
            order = PaperOrder(
                id=str(uuid.uuid4()),
                order_id=order_id,
                intent_id=intent_id,
                venue=venue,
                symbol=symbol,
                side=side,
                order_type=order_type,
                quantity=quantity,
                price=price,
                filled_quantity=_ZERO,
                fee=_ZERO,
                status=OrderStatus.PENDING,
                strategy_id=strategy_id,
                latency_ms=0,
                created_at=now,
                updated_at=now,
            )
            self._orders_by_id[order_id] = order
            return order

    # ------------------------------------------------------------------
    # Balance
    # ------------------------------------------------------------------

    async def get_or_create_balance(self) -> PaperBalance:
        async with self._lock:
            if self._balance is None:
                now = get_clock().now()
                self._balance = PaperBalance(
                    id=str(uuid.uuid4()),
                    environment="paper",
                    total_equity=_INITIAL_EQUITY,
                    available_balance=_INITIAL_EQUITY,
                    margin_used=_ZERO,
                    unrealized_pnl=_ZERO,
                    realized_pnl_today=_ZERO,
                    peak_equity=_INITIAL_EQUITY,
                    created_at=now,
                    updated_at=now,
                )
            return self._balance

    # ------------------------------------------------------------------
    # Atomic fill processing
    # ------------------------------------------------------------------

    async def apply_fill_to_order(
        self,
        order_id: str,
        fill: SimulatedFill,
        *,
        build_events: BuildFillEvents | None = None,
    ) -> tuple[PaperOrder, PaperPosition, PaperBalance, Sequence[OutboxEvent]]:
        async with self._lock:
            order = self._orders_by_id.get(order_id)
            if order is None:
                msg = f"Unknown order_id: {order_id}"
                raise ValueError(msg)
            # The balance row must have been initialised first —
            # production does this during ``start()``.
            if self._balance is None:
                msg = "paper balance not initialized"
                raise RuntimeError(msg)

            now = get_clock().now()

            # Flip order to FILLED
            order.status = OrderStatus.FILLED
            order.filled_quantity = fill.quantity
            order.avg_fill_price = fill.fill_price
            order.fee = fill.fee
            order.slippage_bps = fill.slippage_bps
            order.latency_ms = fill.latency_ms
            order.updated_at = now

            # Keyed by venue too, mirroring the durable store's unique
            # constraint — otherwise the in-memory path would net two exchanges
            # into one position and the tests would not catch it.
            position = self._positions.get((order.venue, order.symbol, order.strategy_id))
            if position is None:
                position = PaperPosition(
                    id=str(uuid.uuid4()),
                    venue=order.venue,
                    symbol=order.symbol,
                    strategy_id=order.strategy_id,
                    side="flat",
                    quantity=_ZERO,
                    avg_entry_price=_ZERO,
                    current_price=fill.fill_price,
                    unrealized_pnl=_ZERO,
                    realized_pnl=_ZERO,
                    position_type="directional",
                    updated_at=now,
                )
                self._positions[(order.venue, order.symbol, order.strategy_id)] = position

            realized_pnl = _ZERO
            is_opening = self._is_opening_trade(position.side, order.side)
            if is_opening:
                self._apply_opening_fill(position, fill, order.side, now)
            else:
                realized_pnl = self._compute_realized_pnl(position, fill.fill_price, fill.quantity)
                self._apply_closing_fill(position, fill, now)

            position.current_price = fill.fill_price
            if position.side != "flat" and position.quantity > _ZERO:
                position.unrealized_pnl = self._compute_unrealized_pnl(position)
            else:
                position.unrealized_pnl = _ZERO
            position.realized_pnl = position.realized_pnl + realized_pnl
            position.updated_at = now

            balance = self._balance
            notional = fill.quantity * fill.fill_price
            if order.side == "buy":
                balance.available_balance = balance.available_balance - notional - fill.fee
            else:
                balance.available_balance = balance.available_balance + notional - fill.fee
            balance.realized_pnl_today = balance.realized_pnl_today + realized_pnl

            total_unrealized = sum(
                (p.unrealized_pnl for p in self._positions.values()),
                _ZERO,
            )
            total_notional = sum(
                (p.quantity * p.current_price for p in self._positions.values() if p.side != "flat"),
                _ZERO,
            )
            balance.unrealized_pnl = total_unrealized
            balance.total_equity = balance.available_balance + total_notional
            if balance.total_equity > balance.peak_equity:
                balance.peak_equity = balance.total_equity
            balance.updated_at = now

            # Non-durable store: we can't enqueue into a transactional
            # outbox, so just compute the events and return them. The
            # caller (service layer) must publish them directly. Losing
            # them on process crash is part of the non-durable contract.
            events: Sequence[OutboxEvent] = (
                tuple(build_events(order, position, balance)) if build_events is not None else ()
            )
            return order, position, balance, events

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    async def get_positions(self) -> list[PaperPosition]:
        return [p for p in self._positions.values() if p.side != "flat"]

    async def get_position_by_symbol(self, symbol: str) -> list[PaperPosition]:
        return [p for p in self._positions.values() if p.symbol == symbol and p.side != "flat"]

    async def update_mark_prices(self, prices: dict[str, Decimal]) -> None:
        async with self._lock:
            for pos in self._positions.values():
                new_price = prices.get(pos.symbol)
                if new_price is None or pos.side == "flat":
                    continue
                pos.current_price = new_price
                pos.unrealized_pnl = self._compute_unrealized_pnl(pos)
                pos.updated_at = get_clock().now()

    async def get_portfolio_summary(self) -> dict[str, Any]:
        balance = self._balance
        positions = [p for p in self._positions.values() if p.side != "flat"]

        if balance is None:
            return {
                "total_equity": str(_INITIAL_EQUITY),
                "available_balance": str(_INITIAL_EQUITY),
                "margin_used": str(_ZERO),
                "unrealized_pnl": str(_ZERO),
                "realized_pnl_today": str(_ZERO),
                "peak_equity": str(_INITIAL_EQUITY),
                "drawdown_pct": str(_ZERO),
                "open_positions": 0,
                "total_exposure": str(_ZERO),
                "positions": [],
            }

        total_exposure = sum((p.quantity * p.current_price for p in positions), _ZERO)
        drawdown_pct = _ZERO
        if balance.peak_equity > _ZERO:
            drawdown_pct = (balance.peak_equity - balance.total_equity) / balance.peak_equity * Decimal("100")

        return {
            "total_equity": str(balance.total_equity),
            "available_balance": str(balance.available_balance),
            "margin_used": str(balance.margin_used),
            "unrealized_pnl": str(balance.unrealized_pnl),
            "realized_pnl_today": str(balance.realized_pnl_today),
            "peak_equity": str(balance.peak_equity),
            "drawdown_pct": str(drawdown_pct),
            "open_positions": len(positions),
            "total_exposure": str(total_exposure),
            "positions": [
                {
                    "symbol": p.symbol,
                    "strategy_id": p.strategy_id,
                    "side": p.side,
                    "quantity": str(p.quantity),
                    "avg_entry_price": str(p.avg_entry_price),
                    "current_price": str(p.current_price),
                    "unrealized_pnl": str(p.unrealized_pnl),
                    "realized_pnl": str(p.realized_pnl),
                }
                for p in positions
            ],
        }

    async def reset_account(self) -> PaperBalance:
        async with self._lock:
            self._orders_by_id.clear()
            self._positions.clear()
            now = get_clock().now()
            self._balance = PaperBalance(
                id=str(uuid.uuid4()),
                environment="paper",
                total_equity=_INITIAL_EQUITY,
                available_balance=_INITIAL_EQUITY,
                margin_used=_ZERO,
                unrealized_pnl=_ZERO,
                realized_pnl_today=_ZERO,
                peak_equity=_INITIAL_EQUITY,
                created_at=now,
                updated_at=now,
            )
            return self._balance

    # ------------------------------------------------------------------
    # Pure accounting helpers (mirror PaperPositionManager)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_opening_trade(position_side: str, order_side: str) -> bool:
        if position_side == "flat":
            return True
        if position_side == "long" and order_side == "buy":
            return True
        if position_side == "short" and order_side == "sell":
            return True
        return False

    @staticmethod
    def _apply_opening_fill(
        position: PaperPosition,
        fill: SimulatedFill,
        order_side: str,
        now: datetime,
    ) -> None:
        if position.side == "flat":
            position.side = "long" if order_side == "buy" else "short"
            position.quantity = fill.quantity
            position.avg_entry_price = fill.fill_price
            position.opened_at = now
        else:
            old_notional = position.quantity * position.avg_entry_price
            new_notional = fill.quantity * fill.fill_price
            new_qty = position.quantity + fill.quantity
            position.avg_entry_price = (old_notional + new_notional) / new_qty
            position.quantity = new_qty

    @staticmethod
    def _apply_closing_fill(
        position: PaperPosition,
        fill: SimulatedFill,
        now: datetime,
    ) -> None:
        remaining = position.quantity - fill.quantity
        if remaining <= _ZERO:
            position.side = "flat"
            position.quantity = _ZERO
            position.avg_entry_price = _ZERO
            position.opened_at = None
        else:
            position.quantity = remaining

    @staticmethod
    def _compute_realized_pnl(
        position: PaperPosition,
        fill_price: Decimal,
        fill_quantity: Decimal,
    ) -> Decimal:
        qty = min(fill_quantity, position.quantity)
        if position.side == "long":
            return (fill_price - position.avg_entry_price) * qty
        if position.side == "short":
            return (position.avg_entry_price - fill_price) * qty
        return _ZERO

    @staticmethod
    def _compute_unrealized_pnl(position: PaperPosition) -> Decimal:
        if position.side == "long":
            return (position.current_price - position.avg_entry_price) * position.quantity
        if position.side == "short":
            return (position.avg_entry_price - position.current_price) * position.quantity
        return _ZERO
