"""Position and balance management for paper trading.

All state is persisted through ``platform_config.get_session`` which is
backed by PostgreSQL (schema ``trading``). The tables are created by
Alembic migration ``0003_mvp_service_tables``. State therefore survives
service restarts, which is the core durability contract for long-running
paper validation.

The atomic entry point for normal fill processing is
:meth:`PaperPositionManager.apply_fill_to_order`, which in a *single*
database transaction:

1. loads (and ``FOR UPDATE`` locks) the order, balance, and position,
2. flips the order to ``FILLED`` with the fill's execution metadata,
3. updates the position (opening/closing logic + unrealized PnL),
4. updates the balance (available, realized PnL today, total equity,
   peak equity, unrealized PnL across the portfolio),
5. inserts any outbox rows passed by the caller into
   ``trading.paper_event_outbox`` (migration ``0006_event_outbox``).

Because all five mutations commit together, there is no torn-write
window where the order shows ``FILLED`` on disk while the position,
balance, or the downstream event emission still reflect the pre-fill
state. The outbox insert is what turns "at-least-once NATS publish"
into a durable property rather than a best-effort one — a separate
:class:`platform_events.outbox.OutboxDispatcher` publishes the rows to
NATS asynchronously.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from paper_execution_svc.fill_simulator import SimulatedFill
from paper_execution_svc.models import PaperBalance, PaperOrder, PaperPosition
from paper_execution_svc.outbox import PaperEventOutbox
from paper_execution_svc.repository import BuildFillEvents
from platform_config import get_clock, get_session
from platform_events.outbox import OutboxEvent, enqueue_events
from platform_models.enums import OrderStatus
from platform_observability import get_logger

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

_INITIAL_EQUITY = Decimal("100000.00000000")
_ZERO = Decimal("0")


class PaperPositionManager:
    """Manages virtual positions and balances for paper trading.

    All mutations happen within database sessions obtained from
    ``platform_config.get_session`` and are committed automatically.
    """

    #: Declares that this implementation persists through service
    #: restarts. Consumers should check this on startup and fail fast
    #: if durability is required but unavailable.
    is_durable: bool = True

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
        """Persist a new paper order in ``pending`` status.

        Any ``outbox_events`` are enqueued in the *same* transaction as
        the order INSERT — a commit failure therefore aborts both the
        order row and the would-be NATS publishes, keeping them in
        lock-step.

        The returned instance is detached from the creation session so
        the caller can safely read its attributes after we return.
        """
        async with get_session() as session:
            order = PaperOrder(
                order_id=order_id,
                intent_id=intent_id,
                venue=venue,
                symbol=symbol,
                side=side,
                order_type=order_type,
                quantity=quantity,
                price=price,
                status=OrderStatus.PENDING,
                strategy_id=strategy_id,
            )
            session.add(order)
            if outbox_events:
                enqueue_events(session, PaperEventOutbox, outbox_events)
            await session.flush()
            # Expunge so attributes are safe to access after the
            # session closes (expire_on_commit=False but explicit is
            # better than relying on the engine default).
            session.expunge(order)
            return order

    # ------------------------------------------------------------------
    # Balance
    # ------------------------------------------------------------------

    async def get_or_create_balance(self) -> PaperBalance:
        """Return the paper balance row, creating one with 100k if absent."""
        async with get_session() as session:
            result = await session.execute(select(PaperBalance).where(PaperBalance.environment == "paper").limit(1))
            balance = result.scalar_one_or_none()

            if balance is not None:
                return balance

            balance = PaperBalance(
                environment="paper",
                total_equity=_INITIAL_EQUITY,
                available_balance=_INITIAL_EQUITY,
                margin_used=_ZERO,
                unrealized_pnl=_ZERO,
                realized_pnl_today=_ZERO,
                peak_equity=_INITIAL_EQUITY,
            )
            session.add(balance)
            await session.flush()
            logger.info(
                "paper_balance_created",
                total_equity=str(balance.total_equity),
            )
            return balance

    # ------------------------------------------------------------------
    # Atomic fill processing (preferred entry point)
    # ------------------------------------------------------------------

    async def apply_fill_to_order(
        self,
        order_id: str,
        fill: SimulatedFill,
        *,
        build_events: BuildFillEvents | None = None,
    ) -> tuple[PaperOrder, PaperPosition, PaperBalance, Sequence[OutboxEvent]]:
        """Flip the order to FILLED and update position/balance atomically.

        Loads the order, balance, and position inside *one* session and
        commits them together with any events produced by
        ``build_events``. If any step fails, the session rolls back and
        no partial state is persisted — the outbox rows roll back with
        the business state, preserving the invariant "event was emitted
        iff state changed".

        Parameters
        ----------
        order_id
            The public order identifier (``paper_orders.order_id``), not
            the UUID primary key.
        fill
            The simulated fill to apply.
        build_events
            Callback that, given the freshly-updated order / position /
            balance, returns the outbox rows to enqueue for this fill.
            Called *before* the session commits so the enqueue and the
            business state mutation land atomically.

        Returns
        -------
        (order, position, balance, events)
            Fresh ORM instances from the just-committed transaction,
            plus the events that were enqueued into the outbox. The
            returned events are *already* persisted — the dispatcher
            will pick them up. The caller receives them only for
            observability (e.g. structured logs).
        """
        async with get_session() as session:
            # Load (and lock) the order we are about to flip.
            order_result = await session.execute(
                select(PaperOrder).where(PaperOrder.order_id == order_id).with_for_update()
            )
            order = order_result.scalar_one()

            # Load (and lock) the paper balance row.
            bal_result = await session.execute(
                select(PaperBalance).where(PaperBalance.environment == "paper").with_for_update().limit(1)
            )
            balance = bal_result.scalar_one()

            # Load (and lock) the position for (symbol, strategy).
            pos_result = await session.execute(
                select(PaperPosition)
                .where(
                    # Venue first: the same symbol on two exchanges is two
                    # positions, and netting them would corrupt both.
                    PaperPosition.venue == order.venue,
                    PaperPosition.symbol == order.symbol,
                    PaperPosition.strategy_id == order.strategy_id,
                )
                .with_for_update()
                .limit(1)
            )
            position = pos_result.scalar_one_or_none()

            now = get_clock().now()

            # --- flip order to FILLED ---
            order.status = OrderStatus.FILLED
            order.filled_quantity = fill.quantity
            order.avg_fill_price = fill.fill_price
            order.fee = fill.fee
            order.slippage_bps = fill.slippage_bps
            order.latency_ms = fill.latency_ms
            order.updated_at = now

            # --- update position + balance in-place on the locked rows ---
            position, balance, _ = await self._apply_fill_in_session(
                session=session,
                order=order,
                fill=fill,
                balance=balance,
                position=position,
                now=now,
            )

            # --- enqueue outbox events in the same transaction ---
            events: Sequence[OutboxEvent] = ()
            if build_events is not None:
                events = tuple(build_events(order, position, balance))
                if events:
                    enqueue_events(session, PaperEventOutbox, events)

            await session.flush()
            logger.info(
                "fill_applied_atomically",
                order_id=order.order_id,
                symbol=order.symbol,
                position_side=position.side,
                position_qty=str(position.quantity),
                outbox_events=len(events),
            )
            return order, position, balance, events

    # ------------------------------------------------------------------
    # Back-compat fill processing (separate session from order-flip)
    # ------------------------------------------------------------------

    async def process_fill(
        self,
        order: PaperOrder,
        fill: SimulatedFill,
    ) -> tuple[PaperPosition, PaperBalance]:
        """Update position and balance after a fill.

        .. note::
           Prefer :meth:`apply_fill_to_order` for new code — that version
           flips the order and updates position/balance atomically in a
           single transaction. This method is retained for callers that
           manage the order-state transition separately.

        Returns the updated (PaperPosition, PaperBalance).
        """
        async with get_session() as session:
            # --- load balance ---
            bal_result = await session.execute(
                select(PaperBalance).where(PaperBalance.environment == "paper").with_for_update().limit(1)
            )
            balance = bal_result.scalar_one()

            # --- load or create position ---
            pos_result = await session.execute(
                select(PaperPosition)
                .where(
                    # Venue first: the same symbol on two exchanges is two
                    # positions, and netting them would corrupt both.
                    PaperPosition.venue == order.venue,
                    PaperPosition.symbol == order.symbol,
                    PaperPosition.strategy_id == order.strategy_id,
                )
                .with_for_update()
                .limit(1)
            )
            position = pos_result.scalar_one_or_none()

            now = get_clock().now()

            position, balance, _ = await self._apply_fill_in_session(
                session=session,
                order=order,
                fill=fill,
                balance=balance,
                position=position,
                now=now,
            )

            await session.flush()
            logger.info(
                "fill_processed",
                order_id=order.order_id,
                symbol=order.symbol,
                position_side=position.side,
                position_qty=str(position.quantity),
            )

            return position, balance

    # ------------------------------------------------------------------
    # Shared helper: apply fill inside an existing session
    # ------------------------------------------------------------------

    async def _apply_fill_in_session(
        self,
        *,
        session: AsyncSession,
        order: PaperOrder,
        fill: SimulatedFill,
        balance: PaperBalance,
        position: PaperPosition | None,
        now: datetime,
    ) -> tuple[PaperPosition, PaperBalance, Decimal]:
        """Apply a fill to *balance* and *position* on the given session.

        If *position* is ``None``, a new one is added to the session.
        Returns ``(position, balance, realized_pnl)``.
        """
        if position is None:
            position = PaperPosition(
                venue=order.venue,
                symbol=order.symbol,
                strategy_id=order.strategy_id,
                side="flat",
                quantity=_ZERO,
                avg_entry_price=_ZERO,
                current_price=fill.fill_price,
                unrealized_pnl=_ZERO,
                realized_pnl=_ZERO,
            )
            session.add(position)

        realized_pnl = _ZERO
        is_opening = self._is_opening_trade(position.side, order.side)

        if is_opening:
            position = self._apply_opening_fill(position, fill, order.side, now)
        else:
            realized_pnl = self._compute_realized_pnl(
                position,
                fill.fill_price,
                fill.quantity,
            )
            position = self._apply_closing_fill(position, fill, now)

        # Update current price and unrealized PnL on the position
        position.current_price = fill.fill_price
        if position.side != "flat" and position.quantity > _ZERO:
            position.unrealized_pnl = self._compute_unrealized_pnl(position)
        else:
            position.unrealized_pnl = _ZERO

        position.realized_pnl = position.realized_pnl + realized_pnl
        position.updated_at = now

        # --- update balance ---
        notional = fill.quantity * fill.fill_price

        if order.side == "buy":
            balance.available_balance = balance.available_balance - notional - fill.fee
        else:
            balance.available_balance = balance.available_balance + notional - fill.fee

        balance.realized_pnl_today = balance.realized_pnl_today + realized_pnl

        # Recompute total equity = available + notional of all positions + unrealized PnL
        all_positions = await self._load_all_positions(session)
        total_unrealized = sum((p.unrealized_pnl for p in all_positions), _ZERO)
        total_notional = sum(
            (p.quantity * p.current_price for p in all_positions if p.side != "flat"),
            _ZERO,
        )
        balance.unrealized_pnl = total_unrealized
        balance.total_equity = balance.available_balance + total_notional
        if balance.total_equity > balance.peak_equity:
            balance.peak_equity = balance.total_equity
        balance.updated_at = now

        return position, balance, realized_pnl

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    async def get_positions(self) -> list[PaperPosition]:
        """Return all non-flat positions."""
        async with get_session() as session:
            result = await session.execute(select(PaperPosition).where(PaperPosition.side != "flat"))
            return list(result.scalars().all())

    async def get_position_by_symbol(self, symbol: str) -> list[PaperPosition]:
        """Return positions for a specific symbol (may span strategies)."""
        async with get_session() as session:
            result = await session.execute(
                select(PaperPosition).where(
                    PaperPosition.symbol == symbol,
                    PaperPosition.side != "flat",
                )
            )
            return list(result.scalars().all())

    async def update_mark_prices(self, prices: dict[str, Decimal]) -> None:
        """Update current prices and unrealized PnL for all open positions."""
        async with get_session() as session:
            result = await session.execute(select(PaperPosition).where(PaperPosition.side != "flat"))
            positions = list(result.scalars().all())

            for pos in positions:
                new_price = prices.get(pos.symbol)
                if new_price is None:
                    continue
                pos.current_price = new_price
                pos.unrealized_pnl = self._compute_unrealized_pnl(pos)
                pos.updated_at = get_clock().now()

            await session.flush()

    async def get_portfolio_summary(self) -> dict[str, Any]:
        """Return a summary of the paper portfolio."""
        async with get_session() as session:
            bal_result = await session.execute(select(PaperBalance).where(PaperBalance.environment == "paper").limit(1))
            balance = bal_result.scalar_one_or_none()

            pos_result = await session.execute(select(PaperPosition).where(PaperPosition.side != "flat"))
            positions = list(pos_result.scalars().all())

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
        """Reset the paper account to initial state: 100k balance, no positions."""
        async with get_session() as session:
            # Clear all positions
            pos_result = await session.execute(select(PaperPosition))
            for pos in pos_result.scalars().all():
                await session.delete(pos)

            # Clear all orders
            from paper_execution_svc.models import PaperOrder

            order_result = await session.execute(select(PaperOrder))
            for order in order_result.scalars().all():
                await session.delete(order)

            # Reset or create balance
            bal_result = await session.execute(select(PaperBalance).where(PaperBalance.environment == "paper").limit(1))
            balance = bal_result.scalar_one_or_none()

            now = get_clock().now()
            if balance is None:
                balance = PaperBalance(environment="paper")
                session.add(balance)
            else:
                balance.total_equity = _INITIAL_EQUITY
                balance.available_balance = _INITIAL_EQUITY
                balance.margin_used = _ZERO
                balance.unrealized_pnl = _ZERO
                balance.realized_pnl_today = _ZERO
                balance.peak_equity = _INITIAL_EQUITY
                balance.updated_at = now

            await session.flush()
            logger.info("paper_account_reset")
            return balance

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_opening_trade(position_side: str, order_side: str) -> bool:
        """Determine whether a trade opens/adds to a position or closes/reduces it."""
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
    ) -> PaperPosition:
        """Update a position for an opening / adding fill (mutates in-place within session)."""
        if position.side == "flat":
            position.side = "long" if order_side == "buy" else "short"
            position.quantity = fill.quantity
            position.avg_entry_price = fill.fill_price
            position.opened_at = now
        else:
            # Adding to existing position: compute new weighted average entry.
            old_notional = position.quantity * position.avg_entry_price
            new_notional = fill.quantity * fill.fill_price
            new_qty = position.quantity + fill.quantity
            position.avg_entry_price = (old_notional + new_notional) / new_qty
            position.quantity = new_qty
        return position

    @staticmethod
    def _apply_closing_fill(
        position: PaperPosition,
        fill: SimulatedFill,
        now: datetime,
    ) -> PaperPosition:
        """Update a position for a reducing / closing fill."""
        remaining = position.quantity - fill.quantity
        if remaining <= _ZERO:
            # Fully closed (or over-closed; clamp to flat).
            position.side = "flat"
            position.quantity = _ZERO
            position.avg_entry_price = _ZERO
            position.opened_at = None
        else:
            position.quantity = remaining
            # Entry price stays the same on partial close.
        return position

    @staticmethod
    def _compute_realized_pnl(
        position: PaperPosition,
        fill_price: Decimal,
        fill_quantity: Decimal,
    ) -> Decimal:
        """Compute realized PnL from closing *fill_quantity* at *fill_price*."""
        qty = min(fill_quantity, position.quantity)
        if position.side == "long":
            return (fill_price - position.avg_entry_price) * qty
        elif position.side == "short":
            return (position.avg_entry_price - fill_price) * qty
        return _ZERO

    @staticmethod
    def _compute_unrealized_pnl(position: PaperPosition) -> Decimal:
        """Compute unrealized PnL based on current vs. entry price."""
        if position.side == "long":
            return (position.current_price - position.avg_entry_price) * position.quantity
        elif position.side == "short":
            return (position.avg_entry_price - position.current_price) * position.quantity
        return _ZERO

    @staticmethod
    async def _load_all_positions(session: AsyncSession) -> list[PaperPosition]:
        """Load all non-flat positions within an existing session."""
        result = await session.execute(select(PaperPosition).where(PaperPosition.side != "flat"))
        return list(result.scalars().all())
