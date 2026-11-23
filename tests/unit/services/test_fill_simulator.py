"""Tests for the paper execution FillSimulator.

Verifies slippage direction, fee calculation, limit fill logic,
and statistical properties of the Beta(2,5) distribution.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest
from paper_execution_svc.fill_simulator import FillSimulator, SimulatedFill


@pytest.fixture
def simulator() -> FillSimulator:
    return FillSimulator(
        slippage_bps=10.0,
        fee_rate_bps=10.0,
        fill_probability=1.0,  # deterministic for tests
        base_latency_ms=50,
    )


class TestSimulatedFillDataclass:
    """Tests for SimulatedFill immutability."""

    @pytest.mark.unit
    def test_frozen(self) -> None:
        fill = SimulatedFill(
            fill_price=Decimal("100"),
            quantity=Decimal("1"),
            fee=Decimal("0.01"),
            fee_currency="USDT",
            slippage_bps=Decimal("1.5"),
            latency_ms=50,
        )
        with pytest.raises(AttributeError):
            fill.fill_price = Decimal("200")  # type: ignore[misc]


class TestMarketFill:
    """Tests for simulate_market_fill."""

    @pytest.mark.unit
    def test_buy_slippage_increases_price(self, simulator: FillSimulator) -> None:
        random.seed(42)
        fill = simulator.simulate_market_fill("buy", Decimal("1"), Decimal("65000"))
        # Buy should get a WORSE (higher) price
        assert fill.fill_price >= Decimal("65000")

    @pytest.mark.unit
    def test_sell_slippage_decreases_price(self, simulator: FillSimulator) -> None:
        random.seed(42)
        fill = simulator.simulate_market_fill("sell", Decimal("1"), Decimal("65000"))
        # Sell should get a WORSE (lower) price
        assert fill.fill_price <= Decimal("65000")

    @pytest.mark.unit
    def test_fee_is_positive(self, simulator: FillSimulator) -> None:
        random.seed(42)
        fill = simulator.simulate_market_fill("buy", Decimal("1"), Decimal("65000"))
        assert fill.fee > 0

    @pytest.mark.unit
    def test_fee_proportional_to_notional(self, simulator: FillSimulator) -> None:
        random.seed(42)
        small = simulator.simulate_market_fill("buy", Decimal("0.1"), Decimal("1000"))
        random.seed(42)
        large = simulator.simulate_market_fill("buy", Decimal("1"), Decimal("1000"))
        assert large.fee > small.fee

    @pytest.mark.unit
    def test_quantity_preserved(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_market_fill("buy", Decimal("2.5"), Decimal("100"))
        assert fill.quantity == Decimal("2.5")

    @pytest.mark.unit
    def test_currency_is_usdt(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_market_fill("buy", Decimal("1"), Decimal("100"))
        assert fill.fee_currency == "USDT"

    @pytest.mark.unit
    def test_latency_within_range(self, simulator: FillSimulator) -> None:
        fills = [simulator.simulate_market_fill("buy", Decimal("1"), Decimal("100")) for _ in range(100)]
        for f in fills:
            assert 50 <= f.latency_ms <= 100  # base + jitter [0, base]

    @pytest.mark.unit
    def test_slippage_bounded(self, simulator: FillSimulator) -> None:
        """Slippage should be between 0 and max_slippage_bps."""
        fills = [simulator.simulate_market_fill("buy", Decimal("1"), Decimal("100")) for _ in range(200)]
        for f in fills:
            assert f.slippage_bps >= 0
            assert f.slippage_bps <= Decimal("10.0")


class TestLimitFill:
    """Tests for simulate_limit_fill."""

    @pytest.mark.unit
    def test_buy_limit_fills_when_price_below(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_limit_fill("buy", Decimal("1"), Decimal("64000"), Decimal("63000"))
        assert fill is not None
        assert fill.fill_price == Decimal("64000")

    @pytest.mark.unit
    def test_buy_limit_no_fill_when_price_above(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_limit_fill("buy", Decimal("1"), Decimal("64000"), Decimal("65000"))
        assert fill is None

    @pytest.mark.unit
    def test_sell_limit_fills_when_price_above(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_limit_fill("sell", Decimal("1"), Decimal("66000"), Decimal("67000"))
        assert fill is not None
        assert fill.fill_price == Decimal("66000")

    @pytest.mark.unit
    def test_sell_limit_no_fill_when_price_below(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_limit_fill("sell", Decimal("1"), Decimal("66000"), Decimal("65000"))
        assert fill is None

    @pytest.mark.unit
    def test_limit_fill_zero_slippage(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_limit_fill("buy", Decimal("1"), Decimal("100"), Decimal("99"))
        assert fill is not None
        assert fill.slippage_bps == Decimal("0")

    @pytest.mark.unit
    def test_fill_probability_zero_never_fills(self) -> None:
        sim = FillSimulator(fill_probability=0.0)
        fill = sim.simulate_limit_fill("buy", Decimal("1"), Decimal("100"), Decimal("50"))
        assert fill is None

    @pytest.mark.unit
    def test_limit_fill_at_exact_price(self, simulator: FillSimulator) -> None:
        fill = simulator.simulate_limit_fill("buy", Decimal("1"), Decimal("100"), Decimal("100"))
        assert fill is not None  # price == limit → eligible


class TestSlippageDistribution:
    """Statistical tests for the Beta(2,5) slippage model."""

    @pytest.mark.unit
    def test_mean_slippage_skewed_low(self) -> None:
        """Beta(2,5) mean = 2/(2+5) ≈ 0.286 — most fills have low slippage."""
        sim = FillSimulator(slippage_bps=10.0)
        random.seed(123)
        fills = [sim.simulate_market_fill("buy", Decimal("1"), Decimal("100")) for _ in range(1000)]
        mean_slip = float(sum(f.slippage_bps for f in fills)) / len(fills)
        # Expected ~2.86 bps (10 * 0.286). Allow [1.5, 4.5] range.
        assert 1.5 < mean_slip < 4.5
