"""API endpoints for the Paper Execution Service."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from platform_security import (
    AuthenticatedPrincipal,
    JWTSettings,
    Permission,
    require_scopes,
)
from sqlalchemy import func, select

from paper_execution_svc.models import PaperOrder
from paper_execution_svc.position_manager import PaperPositionManager
from platform_config import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

_position_manager = PaperPositionManager()


def build_router(*, jwt_settings: JWTSettings, auth_required: bool = True) -> APIRouter:
    """Build the paper-trading router with RBAC guards.

    * read endpoints (balance/positions/orders/summary) — READ_TRADES
    * POST /reset (destructive) — OVERRIDE_RISK

    Reset wipes the paper book — it is the closest paper-side analogue
    to a kill switch, so it lives behind the same high-privilege scope
    as a live risk override.
    """
    router = APIRouter(prefix="/api/v1/paper", tags=["paper-trading"])

    def _scope(perm: Permission) -> Any:
        if not auth_required:

            async def _noop() -> None:
                return None

            return Depends(_noop)
        return Depends(require_scopes(perm, settings=jwt_settings))

    read_guard = _scope(Permission.READ_TRADES)
    override_guard = _scope(Permission.OVERRIDE_RISK)

    @router.get("/balance")
    async def get_balance(
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        """Return the current paper trading balance."""
        balance = await _position_manager.get_or_create_balance()
        return {
            "total_equity": str(balance.total_equity),
            "available_balance": str(balance.available_balance),
            "margin_used": str(balance.margin_used),
            "unrealized_pnl": str(balance.unrealized_pnl),
            "realized_pnl_today": str(balance.realized_pnl_today),
            "peak_equity": str(balance.peak_equity),
            "environment": balance.environment,
            "updated_at": balance.updated_at.isoformat() if balance.updated_at else None,
        }

    @router.get("/positions")
    async def get_positions(
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        """Return all open (non-flat) paper positions."""
        positions = await _position_manager.get_positions()
        return {
            "positions": [
                {
                    "id": p.id,
                    "symbol": p.symbol,
                    "strategy_id": p.strategy_id,
                    "side": p.side,
                    "quantity": str(p.quantity),
                    "avg_entry_price": str(p.avg_entry_price),
                    "current_price": str(p.current_price),
                    "unrealized_pnl": str(p.unrealized_pnl),
                    "realized_pnl": str(p.realized_pnl),
                    "position_type": p.position_type,
                    "opened_at": p.opened_at.isoformat() if p.opened_at else None,
                    "updated_at": p.updated_at.isoformat() if p.updated_at else None,
                }
                for p in positions
            ],
            "count": len(positions),
        }

    @router.get("/positions/{symbol}")
    async def get_positions_for_symbol(
        symbol: str,
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        """Return paper positions for a specific symbol."""
        positions = await _position_manager.get_position_by_symbol(symbol)
        if not positions:
            raise HTTPException(status_code=404, detail=f"No open positions for {symbol}")
        return {
            "positions": [
                {
                    "id": p.id,
                    "symbol": p.symbol,
                    "strategy_id": p.strategy_id,
                    "side": p.side,
                    "quantity": str(p.quantity),
                    "avg_entry_price": str(p.avg_entry_price),
                    "current_price": str(p.current_price),
                    "unrealized_pnl": str(p.unrealized_pnl),
                    "realized_pnl": str(p.realized_pnl),
                    "position_type": p.position_type,
                    "opened_at": p.opened_at.isoformat() if p.opened_at else None,
                    "updated_at": p.updated_at.isoformat() if p.updated_at else None,
                }
                for p in positions
            ],
            "count": len(positions),
        }

    @router.get("/orders")
    async def get_orders(
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        symbol: str | None = Query(default=None),
        status: str | None = Query(default=None),
        from_time: datetime | None = Query(default=None, alias="from", description="Inclusive UTC lower bound"),
        to_time: datetime | None = Query(default=None, alias="to", description="Exclusive UTC upper bound"),
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        """Return order history with pagination and optional filters.

        Naive ``from``/``to`` datetimes are treated as UTC; the range
        filters ``created_at`` (used by the chart signal overlay).
        """

        def _utc(value: datetime | None) -> datetime | None:
            if value is None:
                return None
            return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

        async with get_session() as session:
            query = select(PaperOrder).order_by(PaperOrder.created_at.desc())

            if symbol is not None:
                query = query.where(PaperOrder.symbol == symbol)
            if status is not None:
                query = query.where(PaperOrder.status == status)
            if from_time is not None:
                query = query.where(PaperOrder.created_at >= _utc(from_time))
            if to_time is not None:
                query = query.where(PaperOrder.created_at < _utc(to_time))

            count_query = select(func.count()).select_from(query.subquery())
            total_result = await session.execute(count_query)
            total = total_result.scalar_one()

            query = query.offset(offset).limit(limit)
            result = await session.execute(query)
            orders = list(result.scalars().all())

        return {
            "orders": [
                {
                    "id": o.id,
                    "order_id": o.order_id,
                    "intent_id": o.intent_id,
                    "symbol": o.symbol,
                    "side": o.side,
                    "order_type": o.order_type,
                    "quantity": str(o.quantity),
                    "price": str(o.price) if o.price is not None else None,
                    "filled_quantity": str(o.filled_quantity),
                    "avg_fill_price": str(o.avg_fill_price) if o.avg_fill_price is not None else None,
                    "fee": str(o.fee),
                    "slippage_bps": str(o.slippage_bps) if o.slippage_bps is not None else None,
                    "status": o.status,
                    "strategy_id": o.strategy_id,
                    "latency_ms": o.latency_ms,
                    "created_at": o.created_at.isoformat() if o.created_at else None,
                    "updated_at": o.updated_at.isoformat() if o.updated_at else None,
                }
                for o in orders
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @router.get("/orders/{order_id}")
    async def get_order(
        order_id: str,
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        """Return a single order by its order_id."""
        async with get_session() as session:
            result = await session.execute(select(PaperOrder).where(PaperOrder.order_id == order_id))
            order = result.scalar_one_or_none()

        if order is None:
            raise HTTPException(status_code=404, detail=f"Order {order_id} not found")

        return {
            "id": order.id,
            "order_id": order.order_id,
            "intent_id": order.intent_id,
            "symbol": order.symbol,
            "side": order.side,
            "order_type": order.order_type,
            "quantity": str(order.quantity),
            "price": str(order.price) if order.price is not None else None,
            "filled_quantity": str(order.filled_quantity),
            "avg_fill_price": str(order.avg_fill_price) if order.avg_fill_price is not None else None,
            "fee": str(order.fee),
            "slippage_bps": str(order.slippage_bps) if order.slippage_bps is not None else None,
            "status": order.status,
            "strategy_id": order.strategy_id,
            "latency_ms": order.latency_ms,
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
        }

    @router.post("/reset")
    async def reset_account(
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, Any]:
        """Reset the paper trading account to initial state.

        This is destructive — it clears positions and resets the
        balance. Audit-logged with the actor subject for traceability.
        """
        balance = await _position_manager.reset_account()
        logger.info(
            "paper_account_reset_audit",
            actor=principal.subject if principal else "anonymous",
        )
        return {
            "message": "Paper account reset successfully",
            "total_equity": str(balance.total_equity),
            "available_balance": str(balance.available_balance),
        }

    @router.get("/summary")
    async def get_summary(
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        """Return a full portfolio summary."""
        return await _position_manager.get_portfolio_summary()

    return router
