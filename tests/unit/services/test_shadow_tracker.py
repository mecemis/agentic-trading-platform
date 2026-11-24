"""Tests for paper_execution_svc.shadow — shadow mode execution tracker."""

from __future__ import annotations

from decimal import Decimal

from paper_execution_svc.shadow import ShadowEquityPoint, ShadowOrder, ShadowTracker

# ---------------------------------------------------------------------------
# Basic shadow tracking
# ---------------------------------------------------------------------------


class TestShadowTracker:
    def test_initial_state(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="example-momentum-v1",
            initial_capital=100_000.0,
        )
        assert tracker.current_equity == 100_000.0
        assert len(tracker.orders) == 0
        assert len(tracker.equity_curve) == 0

    def test_process_long_signal(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
            initial_capital=100_000.0,
        )
        order = tracker.process_signal(
            symbol="BTCUSDT",
            direction="long",
            quantity=1.0,
            reference_price=50000.0,
            timestamp="2025-01-01T00:00:00Z",
        )
        assert isinstance(order, ShadowOrder)
        assert order.direction == "long"
        assert order.fill_price is not None
        assert order.fill_price > 0

    def test_close_produces_counterfactual_pnl(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=0.0,
        )
        # Open long
        tracker.process_signal(
            symbol="BTCUSDT",
            direction="long",
            quantity=1.0,
            reference_price=50000.0,
            timestamp="2025-01-01T00:00:00Z",
        )
        # Close long at higher price
        close_order = tracker.process_signal(
            symbol="BTCUSDT",
            direction="close_long",
            quantity=1.0,
            reference_price=51000.0,
            timestamp="2025-01-01T01:00:00Z",
        )
        assert close_order.would_have_pnl is not None
        # With zero slippage/fees, PnL should be close to 1000
        assert close_order.would_have_pnl > 0

    def test_equity_tracking(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=0.0,
        )
        point = tracker.record_equity_snapshot("2025-01-01T00:00:00Z")
        assert isinstance(point, ShadowEquityPoint)
        assert point.equity == 100_000.0
        assert point.drawdown_pct == 0.0

    def test_fees_reduce_equity(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=100.0,  # 1% fee
        )
        tracker.process_signal(
            symbol="BTCUSDT",
            direction="long",
            quantity=1.0,
            reference_price=50000.0,
        )
        # Equity should be reduced by the fee
        assert tracker.current_equity < 100_000.0

    def test_multiple_symbols(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
        )
        tracker.process_signal("BTCUSDT", "long", 0.5, 50000.0)
        tracker.process_signal("ETHUSDT", "long", 5.0, 3000.0)
        assert len(tracker.orders) == 2

    def test_mark_to_market(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=0.0,
        )
        tracker.process_signal("BTCUSDT", "long", 1.0, 50000.0)
        # Mark up
        tracker.mark_to_market({"BTCUSDT": 52000.0})
        assert tracker.current_equity > 100_000.0

    def test_duplicate_symbol_ignored(self) -> None:
        tracker = ShadowTracker(
            candidate_id="cand-1",
            strategy_id="test",
        )
        tracker.process_signal("BTCUSDT", "long", 1.0, 50000.0)
        # Second long on same symbol should be ignored (already have position)
        tracker.process_signal("BTCUSDT", "long", 1.0, 51000.0)
        assert len(tracker.orders) == 2  # both logged


# ---------------------------------------------------------------------------
# Float-drift regression tests
#
# `_equity` and `_peak_equity` are running totals updated on every fill.
# Plain float `+=` accumulates rounding error past 1e-12 over a few thousand
# fills, which leaks into the drawdown gauge and triggers spurious paper-vs-
# shadow divergence on long-running candidates. The accumulator now uses
# Decimal internally and converts to float at the API boundary.
# ---------------------------------------------------------------------------


class TestShadowTrackerNoDrift:
    def test_repeated_open_close_preserves_starting_equity(self) -> None:
        """A round-trip at the same price with zero fees/slippage must
        leave equity exactly at the starting value. Repeated thousands of
        times, float drift should still not appear.
        """
        tracker = ShadowTracker(
            candidate_id="cand-drift",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=0.0,
        )
        for i in range(2000):
            tracker.process_signal("BTCUSDT", "long", 0.1, 50000.0, timestamp=f"t{i}-open")
            tracker.process_signal(
                "BTCUSDT",
                "close_long",
                0.1,
                50000.0,
                timestamp=f"t{i}-close",
            )
        assert tracker.current_equity == 100_000.0

    def test_alternating_pnl_nets_to_zero_exactly(self) -> None:
        """Alternating profit/loss round-trips that net to zero per Decimal
        must leave equity exactly at the starting value.
        """
        tracker = ShadowTracker(
            candidate_id="cand-drift",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=0.0,
        )
        for i in range(500):
            # Cycle 1: +$100 round-trip, Cycle 2: -$100 round-trip → nets 0.
            entry = 50000.0
            exit_up = 50100.0
            tracker.process_signal("BTCUSDT", "long", 1.0, entry, timestamp=f"t{i}a-open")
            tracker.process_signal("BTCUSDT", "close_long", 1.0, exit_up, timestamp=f"t{i}a-close")
            tracker.process_signal("BTCUSDT", "long", 1.0, exit_up, timestamp=f"t{i}b-open")
            tracker.process_signal("BTCUSDT", "close_long", 1.0, entry, timestamp=f"t{i}b-close")
        assert tracker.current_equity == 100_000.0

    def test_drawdown_zero_when_equity_at_peak(self) -> None:
        """Drawdown must be exactly zero (not 1e-15) when equity sits at
        peak after thousands of round-trips. Float drift here surfaces in
        the divergence detector as spurious paper-vs-shadow gap.
        """
        tracker = ShadowTracker(
            candidate_id="cand-drift",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=0.0,
            fee_rate_bps=0.0,
        )
        for i in range(2000):
            tracker.process_signal("BTCUSDT", "long", 0.1, 50000.0, timestamp=f"t{i}-open")
            tracker.process_signal("BTCUSDT", "close_long", 0.1, 50000.0, timestamp=f"t{i}-close")
        snapshot = tracker.record_equity_snapshot("end")
        assert snapshot.drawdown_pct == 0.0

    def test_running_equity_matches_decimal_sum_under_realistic_fees(self) -> None:
        """Realistic fractional fees + slippage on 2000 round-trips. Float
        ``+=`` accumulates drift past 1e-12 (observed -7e-11 in production
        repro); the running equity must still match the Decimal-exact sum
        of the stored order pnls and fees so the divergence detector
        doesn't see phantom paper-vs-shadow gap.
        """
        tracker = ShadowTracker(
            candidate_id="cand-drift",
            strategy_id="test",
            initial_capital=100_000.0,
            slippage_bps=5.0,
            fee_rate_bps=10.0,
        )
        for i in range(2000):
            price = 50000.123 + (i % 7) * 0.7
            tracker.process_signal("BTCUSDT", "long", 0.0033, price, timestamp=f"t{i}-o")
            tracker.process_signal("BTCUSDT", "close_long", 0.0033, price, timestamp=f"t{i}-c")

        # Decimal-exact reconstruction from the stored order log.
        expected = Decimal("100000")
        for order in tracker.orders:
            if order.would_have_pnl is not None:
                expected += Decimal(str(order.would_have_pnl))
            expected -= Decimal(str(order.fee))

        # The running equity (Decimal) must agree exactly with the Decimal
        # sum — any drift would corrupt the divergence detector. The float
        # accessor may lose <=1 ULP at the wire boundary but never compounds.
        assert tracker.current_equity_decimal == expected
