"""Shadow mode execution — mirrors live signals without real capital.

Shadow mode runs a candidate strategy alongside live trading to validate
it produces acceptable results before promotion to LIVE. Orders are logged
for counterfactual analysis but never routed to exchanges.

This module provides the in-memory shadow tracker. Persistence to the
trading.shadow_orders and trading.sandbox_equity_curves tables is handled
by the service layer.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from paper_execution_svc.fill_simulator import FillSimulator
from platform_config import get_clock

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ShadowOrder:
    """A shadow order logged for counterfactual analysis."""

    order_id: str
    strategy_id: str
    candidate_id: str
    symbol: str
    side: str  # buy / sell
    direction: str  # long / short / close_long / close_short
    quantity: float
    reference_price: float
    fill_price: float | None
    fee: float
    slippage_bps: float
    would_have_pnl: float | None  # counterfactual PnL if executed
    timestamp: str  # ISO


@dataclass(frozen=True)
class ShadowEquityPoint:
    """A point on the shadow equity curve."""

    timestamp: str
    equity: float
    drawdown_pct: float
    open_position_count: int


@dataclass
class _ShadowPosition:
    """Mutable internal position for shadow tracking."""

    position_id: str
    direction: str
    entry_price: float
    quantity: float
    entry_at: str
    entry_fee: float


# ---------------------------------------------------------------------------
# Shadow tracker
# ---------------------------------------------------------------------------


class ShadowTracker:
    """Tracks shadow execution for a single strategy candidate.

    Maintains virtual positions and equity for counterfactual analysis.
    No real orders are placed; no database mutations occur here.
    """

    def __init__(
        self,
        candidate_id: str,
        strategy_id: str,
        initial_capital: float = 100_000.0,
        slippage_bps: float = 5.0,
        fee_rate_bps: float = 10.0,
    ) -> None:
        self._candidate_id = candidate_id
        self._strategy_id = strategy_id
        # Equity / peak_equity are accumulators updated on every fill — store
        # as Decimal to avoid float drift past 1e-12 over thousands of fills,
        # which leaks into the drawdown gauge and the paper-vs-shadow
        # divergence detector. Public API converts to float at the boundary.
        self._initial_capital = Decimal(str(initial_capital))
        self._equity: Decimal = self._initial_capital
        self._peak_equity: Decimal = self._initial_capital
        self._fill_sim = FillSimulator(
            slippage_bps=slippage_bps,
            fee_rate_bps=fee_rate_bps,
        )

        self._positions: dict[str, _ShadowPosition] = {}  # symbol -> position
        self._orders: list[ShadowOrder] = []
        self._equity_curve: list[ShadowEquityPoint] = []

    @property
    def orders(self) -> list[ShadowOrder]:
        return list(self._orders)

    @property
    def equity_curve(self) -> list[ShadowEquityPoint]:
        return list(self._equity_curve)

    @property
    def current_equity(self) -> float:
        """Current equity as a float for JSON/wire-format consumers.

        Float representation may lose up to 1 ULP versus the underlying
        Decimal but does NOT compound across fills — the accumulator stays
        in Decimal. Callers that need exact equality (e.g. paper-vs-shadow
        divergence detector) should use :pyattr:`current_equity_decimal`.
        """
        return float(self._equity)

    @property
    def current_equity_decimal(self) -> Decimal:
        """Exact running equity. Use for any comparison that must not drift."""
        return self._equity

    def process_signal(
        self,
        symbol: str,
        direction: str,
        quantity: float,
        reference_price: float,
        timestamp: str | None = None,
    ) -> ShadowOrder:
        """Process a signal in shadow mode.

        Simulates what would happen if this signal were executed.
        Returns the shadow order for logging.
        """
        ts = timestamp or get_clock().now().isoformat()
        side = "buy" if direction in ("long", "close_short") else "sell"

        fill = self._fill_sim.simulate_market_fill(
            side=side,
            quantity=Decimal(str(quantity)),
            reference_price=Decimal(str(reference_price)),
        )

        would_have_pnl: float | None = None

        if direction in ("close_long", "close_short"):
            pos = self._positions.pop(symbol, None)
            if pos is not None:
                pnl_d = self._compute_pnl_decimal(pos, fill.fill_price)
                would_have_pnl = float(pnl_d)
                self._equity = self._equity + pnl_d - fill.fee
        elif direction in ("long", "short") and symbol not in self._positions:
            self._positions[symbol] = _ShadowPosition(
                position_id=str(uuid.uuid4()),
                direction=direction,
                entry_price=float(fill.fill_price),
                quantity=float(fill.quantity),
                entry_at=ts,
                entry_fee=float(fill.fee),
            )
            self._equity = self._equity - fill.fee

        if self._equity > self._peak_equity:
            self._peak_equity = self._equity

        order = ShadowOrder(
            order_id=f"shadow-{uuid.uuid4().hex[:16]}",
            strategy_id=self._strategy_id,
            candidate_id=self._candidate_id,
            symbol=symbol,
            side=side,
            direction=direction,
            quantity=quantity,
            reference_price=reference_price,
            fill_price=float(fill.fill_price),
            fee=float(fill.fee),
            slippage_bps=float(fill.slippage_bps),
            would_have_pnl=would_have_pnl,
            timestamp=ts,
        )
        self._orders.append(order)
        return order

    def record_equity_snapshot(self, timestamp: str | None = None) -> ShadowEquityPoint:
        """Record current equity state including unrealized PnL."""
        ts = timestamp or get_clock().now().isoformat()
        dd_pct = Decimal(0)
        if self._peak_equity > 0:
            dd_pct = (self._peak_equity - self._equity) / self._peak_equity * Decimal(100)

        point = ShadowEquityPoint(
            timestamp=ts,
            equity=float(self._equity),
            drawdown_pct=float(max(Decimal(0), dd_pct)),
            open_position_count=len(self._positions),
        )
        self._equity_curve.append(point)
        return point

    def mark_to_market(self, prices: dict[str, float]) -> None:
        """Update equity based on current market prices (unrealized PnL)."""
        unrealized = Decimal(0)
        for symbol, pos in self._positions.items():
            price = prices.get(symbol)
            if price is not None:
                unrealized += self._compute_pnl_decimal(pos, Decimal(str(price)))

        # Equity = initial + realized gains - fees + unrealized.
        # Decimal end-to-end so the running _equity stays exactly in sync
        # with the order log on the next process_signal.
        realized = sum(
            (Decimal(str(o.would_have_pnl)) for o in self._orders if o.would_have_pnl is not None),
            start=Decimal(0),
        )
        total_fees = sum((Decimal(str(o.fee)) for o in self._orders), start=Decimal(0))
        self._equity = self._initial_capital + realized - total_fees + unrealized

        if self._equity > self._peak_equity:
            self._peak_equity = self._equity

    @staticmethod
    def _compute_pnl_decimal(pos: _ShadowPosition, exit_price: Decimal) -> Decimal:
        entry = Decimal(str(pos.entry_price))
        qty = Decimal(str(pos.quantity))
        if pos.direction == "long":
            return (exit_price - entry) * qty
        return (entry - exit_price) * qty
