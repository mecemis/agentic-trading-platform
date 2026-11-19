"""Simulated order fill logic with realistic slippage and fees."""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class SimulatedFill:
    """Immutable result of a simulated fill."""

    fill_price: Decimal
    quantity: Decimal
    fee: Decimal
    fee_currency: str
    slippage_bps: Decimal
    latency_ms: int


class FillSimulator:
    """Simulates order fills with configurable slippage and fees.

    Parameters
    ----------
    slippage_bps : float
        Maximum slippage in basis points (applied to market orders).
    fee_rate_bps : float
        Fee rate in basis points (applied to notional).
    fill_probability : float
        Probability that a limit order gets filled (0.0 -- 1.0).
    base_latency_ms : int
        Base simulated latency in milliseconds; jitter is added on top.
    """

    def __init__(
        self,
        slippage_bps: float = 5.0,
        fee_rate_bps: float = 10.0,
        fill_probability: float = 0.95,
        base_latency_ms: int = 50,
    ) -> None:
        self._max_slippage_bps = Decimal(str(slippage_bps))
        self._fee_rate_bps = Decimal(str(fee_rate_bps))
        self._fill_probability = fill_probability
        self._base_latency_ms = base_latency_ms

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def simulate_market_fill(
        self,
        side: str,
        quantity: Decimal,
        reference_price: Decimal,
    ) -> SimulatedFill:
        """Simulate a market order fill.

        - Slippage is random between 0 and *max_slippage_bps*, skewed toward
          the lower end via a beta distribution.
        - Buy orders receive a *worse* (higher) price; sell orders get lower.
        - Fee = notional * fee_rate_bps / 10_000.
        - Latency = base + uniform jitter [0, base].
        """
        slippage_bps = self._random_slippage()
        fill_price = self._apply_slippage(side, reference_price, slippage_bps)
        notional = quantity * fill_price
        fee = (notional * self._fee_rate_bps / Decimal("10000")).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
        latency_ms = self._random_latency()

        return SimulatedFill(
            fill_price=fill_price,
            quantity=quantity,
            fee=fee,
            fee_currency="USDT",
            slippage_bps=slippage_bps,
            latency_ms=latency_ms,
        )

    def simulate_limit_fill(
        self,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        current_price: Decimal,
    ) -> SimulatedFill | None:
        """Simulate a limit order fill.

        Returns ``None`` when the simulated market does not reach the limit
        price (determined by *fill_probability* and price relationship).

        A buy-limit fills only when current_price <= limit_price.
        A sell-limit fills only when current_price >= limit_price.
        Even when the price condition is met, there is a random chance of
        no fill (controlled by *fill_probability*).
        """
        price_eligible = (side == "buy" and current_price <= limit_price) or (
            side == "sell" and current_price >= limit_price
        )

        if not price_eligible:
            return None

        if random.random() > self._fill_probability:
            return None

        # Limit orders fill at exactly the limit price (best-case simulation).
        fill_price = limit_price
        notional = quantity * fill_price
        fee = (notional * self._fee_rate_bps / Decimal("10000")).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
        latency_ms = self._random_latency()

        return SimulatedFill(
            fill_price=fill_price,
            quantity=quantity,
            fee=fee,
            fee_currency="USDT",
            slippage_bps=Decimal("0"),
            latency_ms=latency_ms,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _random_slippage(self) -> Decimal:
        """Return a random slippage in bps, skewed toward the lower end.

        Uses a Beta(2, 5) distribution so most fills cluster near zero
        slippage while still allowing occasional larger slippage.
        """
        raw = random.betavariate(2.0, 5.0)
        bps = self._max_slippage_bps * Decimal(str(raw))
        return bps.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    def _apply_slippage(self, side: str, price: Decimal, slippage_bps: Decimal) -> Decimal:
        """Apply directional slippage to a reference price.

        Buys get a worse (higher) price; sells get a worse (lower) price.
        """
        multiplier = slippage_bps / Decimal("10000")
        if side == "buy":
            adjusted = price * (Decimal("1") + multiplier)
        else:
            adjusted = price * (Decimal("1") - multiplier)
        return adjusted.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)

    def _random_latency(self) -> int:
        """Return base latency plus uniform jitter."""
        jitter = random.randint(0, self._base_latency_ms)
        return self._base_latency_ms + jitter
