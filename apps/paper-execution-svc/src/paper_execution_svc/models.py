"""Database models for the Paper Execution Service (schema: trading)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from platform_config import Base, get_clock


def _new_uuid() -> str:
    return str(uuid.uuid4())


def _utc_now():
    return get_clock().now()


class PaperBalance(Base):
    """Virtual paper trading balance."""

    __tablename__ = "paper_balances"
    __table_args__ = {"schema": "trading"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    environment: Mapped[str] = mapped_column(String(20), nullable=False, default="paper")
    total_equity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("100000.00000000"))
    available_balance: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("100000.00000000")
    )
    margin_used: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    unrealized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    realized_pnl_today: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    peak_equity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("100000.00000000"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class PaperOrder(Base):
    """Virtual paper order."""

    __tablename__ = "paper_orders"
    __table_args__ = {"schema": "trading"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    order_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    intent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Which exchange this order is for (migration 0052). The fill path looks the
    #: position up from the order, so without it a fill could not say which
    #: venue's position to touch.
    venue: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)
    order_type: Mapped[str] = mapped_column(String(20), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    filled_quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    avg_fill_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    fee: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    slippage_bps: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class PaperPosition(Base):
    """Virtual paper position -- per (venue, symbol, strategy_id).

    Venue is part of the key (migration 0052) for the same reason it is on the
    live book: the same symbol held on two exchanges is two positions. Netting
    them into one row would make the paper book unable to rehearse the live one.
    """

    __tablename__ = "paper_positions"
    __table_args__ = (
        UniqueConstraint("venue", "symbol", "strategy_id", name="uq_paper_pos_venue_sym_strat"),
        {"schema": "trading"},
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    #: No ORM default on purpose: a position that cannot say which exchange it
    #: belongs to must fail to construct, not silently land on the legacy venue.
    #: The server-side default exists only to protect the deploy window.
    venue: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False, default="flat")
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    avg_entry_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    current_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    unrealized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    position_type: Mapped[str] = mapped_column(String(20), nullable=False, default="directional")
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )
