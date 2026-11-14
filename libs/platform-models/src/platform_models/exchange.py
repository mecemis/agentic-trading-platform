"""Exchange adapter protocol and mock implementation.

All execution services (live, paper, backtest) depend on this protocol.
Only the adapter implementation differs — strategy code never knows which
adapter is active. This is the key architectural invariant that ensures
paper results reproduce live behavior.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable
from uuid import uuid4


@dataclass(frozen=True)
class OrderRequest:
    """Immutable order submission request."""

    symbol: str
    side: str  # "buy" | "sell"
    order_type: str  # "market" | "limit" | "stop_market" | "stop_limit"
    quantity: Decimal
    price: Decimal | None = None
    stop_price: Decimal | None = None
    client_order_id: str = field(default_factory=lambda: str(uuid4()))
    strategy_id: str = ""


@dataclass(frozen=True)
class OrderResult:
    """Immutable order result returned by the exchange adapter."""

    internal_order_id: str
    exchange_order_id: str | None
    symbol: str
    side: str
    order_type: str
    status: str
    # Valid values:
    #   "submitted" — order accepted, no fill data yet
    #   "filled"    — fully filled; ``filled_quantity`` and
    #                 ``avg_fill_price`` are populated
    #   "partial"   — partially filled
    #   "rejected"  — exchange returned a structured rejection (e.g.
    #                 insufficient balance, invalid params)
    #   "cancelled" — order cancelled (by user or exchange)
    #   "unknown"   — exchange has no record of this client_order_id.
    #                 Distinct from "rejected": the exchange did not
    #                 refuse — it never saw the order, OR cannot find
    #                 it under the COID we asked for. Returned by
    #                 ``get_order_status`` when Binance responds with
    #                 ``-2013 Order does not exist``. Operator should
    #                 investigate (transient indexing race, wrong
    #                 COID, or an order that never landed).
    requested_quantity: Decimal
    filled_quantity: Decimal = Decimal("0")
    avg_fill_price: Decimal | None = None
    fee: Decimal = Decimal("0")
    fee_currency: str = "USDT"
    slippage_bps: Decimal = Decimal("0")
    latency_ms: int = 0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))  # clock-ban-allow
    error_message: str | None = None


@dataclass(frozen=True)
class Position:
    """Current position state as reported by the exchange adapter."""

    symbol: str
    side: str  # "long" | "short" | "flat"
    quantity: Decimal
    avg_entry_price: Decimal
    unrealized_pnl: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")


@dataclass(frozen=True)
class Balance:
    """Account balance as reported by the exchange adapter."""

    total_equity: Decimal
    available_balance: Decimal
    margin_used: Decimal = Decimal("0")
    unrealized_pnl: Decimal = Decimal("0")


@dataclass(frozen=True)
class AssetHolding:
    """One asset in a venue's wallet: how much, and how much of it is usable.

    :class:`Balance` answers "what is this account worth" in quote terms. It
    cannot answer "what do I actually hold", which is a different question the
    moment an account contains anything but USDT — and every spot account does.

    ``quote_value`` always comes from the venue holding the asset — either its
    own reported valuation (OKX ``eqUsd``, Bybit ``usdValue``) or quantity times
    its own last traded price (Binance, which reports no valuation but does quote
    the pair). The source is deliberately never a *different* market: a balance
    on one exchange priced off another's book is a number nobody stands behind,
    and it would be indistinguishable from one that is.

    ``None`` means the venue could not price it — the pair is unlisted there, or
    the quote call failed. The UI must render that as unknown, never as zero: a
    missing price and a worthless holding look nothing alike to an operator.
    """

    asset: str
    free: Decimal
    locked: Decimal = Decimal("0")
    quote_value: Decimal | None = None

    @property
    def total(self) -> Decimal:
        return self.free + self.locked


@runtime_checkable
class BalanceReader(Protocol):
    """The read-only face of an exchange account.

    Deliberately NOT a subset of :class:`ExecutionAdapter` by inheritance —
    the point is that a value typed as ``BalanceReader`` has no order method to
    call. Holdings code holds these instead of adapters, so "this path cannot
    trade" is enforced by the type checker rather than by reviewer vigilance.

    See :class:`~reconciliation_svc.readonly.ReadOnlyVenue` for the wrapper that
    turns an adapter into one.
    """

    async def get_balance(self) -> Balance:
        """Account equity in quote terms."""
        ...

    async def get_positions(self) -> list[Position]:
        """Open positions, if the venue has a derivatives concept."""
        ...

    async def get_asset_holdings(self) -> list[AssetHolding]:
        """Every asset held, one entry per currency."""
        ...


@runtime_checkable
class ExecutionAdapter(Protocol):
    """Protocol for exchange execution adapters.

    Implementations:
      - LiveBinanceAdapter  (live-execution-svc)
      - PaperAdapter        (paper-execution-svc)
      - BacktestAdapter     (backtest-engine-svc)
      - MockAdapter         (testing)

    The adapter is the ONLY boundary where live vs. paper behavior differs.
    """

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        """Submit an order to the exchange (or simulated exchange)."""
        ...

    async def cancel_order(self, symbol: str, order_id: str) -> OrderResult:
        """Cancel an open order."""
        ...

    async def get_order_status(self, symbol: str, order_id: str) -> OrderResult:
        """Get current status of an order."""
        ...

    async def get_positions(self) -> list[Position]:
        """Get all open positions."""
        ...

    async def get_balance(self) -> Balance:
        """Get current account balance."""
        ...

    async def list_open_orders(self, symbol: str | None = None) -> list[OrderResult]:
        """List all open (non-terminal) orders on the exchange.

        An order is "open" if its status is ``submitted`` or ``partial``
        — i.e. anything still eligible for fills. Terminal states
        (``filled``, ``cancelled``, ``rejected``) are excluded.

        Used by ``reconciliation-svc`` to detect orphan orders (exchange
        has it; we don't) and missing-local orders (we think it's open;
        exchange doesn't have it).
        """
        ...


class MockExchangeAdapter:
    """In-memory mock adapter for testing.

    Fills all market orders instantly at a configurable price.
    Tracks positions and balances in memory.
    """

    def __init__(
        self,
        *,
        initial_balance: Decimal = Decimal("100000.00"),
        default_fill_price: Decimal = Decimal("65000.00"),
        slippage_bps: Decimal = Decimal("5"),
        fill_latency_ms: int = 10,
    ) -> None:
        self._balance = initial_balance
        self._available = initial_balance
        self._default_price = default_fill_price
        self._slippage_bps = slippage_bps
        self._fill_latency_ms = fill_latency_ms
        self._positions: dict[str, Position] = {}
        self._orders: dict[str, OrderResult] = {}
        self._fill_prices: dict[str, Decimal] = {}

    def set_fill_price(self, symbol: str, price: Decimal) -> None:
        """Set the simulated fill price for a symbol."""
        self._fill_prices[symbol] = price

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        """Simulate order execution with instant market fills."""
        fill_price = self._fill_prices.get(request.symbol, self._default_price)

        # Apply slippage for market orders
        if request.order_type == "market":
            slippage_multiplier = self._slippage_bps / Decimal("10000")
            if request.side == "buy":
                fill_price = fill_price * (1 + slippage_multiplier)
            else:
                fill_price = fill_price * (1 - slippage_multiplier)

        notional = request.quantity * fill_price
        fee = notional * Decimal("0.001")  # 10bps fee

        result = OrderResult(
            internal_order_id=request.client_order_id,
            exchange_order_id=f"mock-{uuid4().hex[:8]}",
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            status="filled",
            requested_quantity=request.quantity,
            filled_quantity=request.quantity,
            avg_fill_price=fill_price,
            fee=fee,
            fee_currency="USDT",
            slippage_bps=self._slippage_bps,
            latency_ms=self._fill_latency_ms,
        )

        self._orders[request.client_order_id] = result

        # Update position tracking
        current = self._positions.get(request.symbol)
        if current is None or current.side == "flat":
            side = "long" if request.side == "buy" else "short"
            self._positions[request.symbol] = Position(
                symbol=request.symbol,
                side=side,
                quantity=request.quantity,
                avg_entry_price=fill_price,
            )
        else:
            # Simplified: same-direction adds, opposite closes
            if (current.side == "long" and request.side == "buy") or (
                current.side == "short" and request.side == "sell"
            ):
                new_qty = current.quantity + request.quantity
                new_avg = (current.avg_entry_price * current.quantity + fill_price * request.quantity) / new_qty
                self._positions[request.symbol] = Position(
                    symbol=request.symbol,
                    side=current.side,
                    quantity=new_qty,
                    avg_entry_price=new_avg,
                )
            else:
                remaining = current.quantity - request.quantity
                if remaining > 0:
                    self._positions[request.symbol] = Position(
                        symbol=request.symbol,
                        side=current.side,
                        quantity=remaining,
                        avg_entry_price=current.avg_entry_price,
                    )
                else:
                    self._positions[request.symbol] = Position(
                        symbol=request.symbol,
                        side="flat",
                        quantity=Decimal("0"),
                        avg_entry_price=Decimal("0"),
                    )

        # Update balance
        if request.side == "buy":
            self._available -= notional + fee
        else:
            self._available += notional - fee

        return result

    async def cancel_order(self, symbol: str, order_id: str) -> OrderResult:
        """Cancel is always successful in the mock (no partial fills)."""
        if order_id in self._orders:
            original = self._orders[order_id]
            cancelled = OrderResult(
                internal_order_id=original.internal_order_id,
                exchange_order_id=original.exchange_order_id,
                symbol=original.symbol,
                side=original.side,
                order_type=original.order_type,
                status="cancelled",
                requested_quantity=original.requested_quantity,
            )
            self._orders[order_id] = cancelled
            return cancelled
        return OrderResult(
            internal_order_id=order_id,
            exchange_order_id=None,
            symbol=symbol,
            side="buy",
            order_type="unknown",
            status="cancelled",
            requested_quantity=Decimal("0"),
            error_message="Order not found",
        )

    async def get_order_status(self, symbol: str, order_id: str) -> OrderResult:
        """Return stored order result."""
        if order_id in self._orders:
            return self._orders[order_id]
        return OrderResult(
            internal_order_id=order_id,
            exchange_order_id=None,
            symbol=symbol,
            side="buy",
            order_type="unknown",
            status="rejected",
            requested_quantity=Decimal("0"),
            error_message="Order not found",
        )

    async def get_positions(self) -> list[Position]:
        """Return all non-flat positions."""
        return [p for p in self._positions.values() if p.side != "flat"]

    async def get_balance(self) -> Balance:
        """Return current balance state."""
        unrealized = sum(p.unrealized_pnl for p in self._positions.values() if p.side != "flat")
        return Balance(
            total_equity=self._balance + unrealized,
            available_balance=self._available,
            unrealized_pnl=unrealized,
        )

    async def list_open_orders(self, symbol: str | None = None) -> list[OrderResult]:
        """Return open (non-terminal) orders, optionally filtered by symbol.

        The mock fills market orders instantly, so ``_orders`` typically
        contains only terminal records. Tests that need open orders on
        the exchange should call :meth:`inject_open_order` to seed one.
        """
        open_statuses = {"submitted", "partial"}
        return [
            order
            for order in self._orders.values()
            if order.status in open_statuses and (symbol is None or order.symbol == symbol)
        ]

    def inject_open_order(self, order: OrderResult) -> None:
        """Testing aid: place an open order into the mock directly.

        Lets reconciliation tests construct the ``exchange has it / we
        don't`` orphan scenario without driving the full order flow
        through ``submit_order`` (which would fill it instantly).
        """
        self._orders[order.internal_order_id] = order
