"""Unit tests for the Phase 4 Candidate 7 order-imbalance strategy.

Pins the threshold-mode semantics: entry on |I| > entry_threshold,
exit on imbalance reversion / time barrier / stop_loss.

Cartea Ch. 12 reference: order-book imbalance is short-term-predictive
of price direction. We don't test that predictability here (that's the
BT's job once we have ≥7 days of real LOB data). We test the
execution mechanics — that entries/exits/sizing follow spec exactly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from backtest_engine_svc.order_imbalance import (
    OrderImbalanceParams,
    _imbalance_from_lob,
    backtest_order_imbalance,
)

# ---------------------------------------------------------------------------
# Pure imbalance computation
# ---------------------------------------------------------------------------


class TestImbalanceComputation:
    def test_balanced_book_zero(self) -> None:
        assert _imbalance_from_lob([1.0, 2.0], [1.0, 2.0]) == 0.0

    def test_pure_buy_pressure(self) -> None:
        assert _imbalance_from_lob([10.0], [0.0]) == 1.0

    def test_pure_sell_pressure(self) -> None:
        assert _imbalance_from_lob([0.0], [10.0]) == -1.0

    def test_partial_buy_pressure(self) -> None:
        # 3:1 bids:asks → (3-1)/(3+1) = 0.5
        assert _imbalance_from_lob([3.0], [1.0]) == 0.5

    def test_empty_book_zero(self) -> None:
        assert _imbalance_from_lob([], []) == 0.0
        assert _imbalance_from_lob([0.0], [0.0]) == 0.0


# ---------------------------------------------------------------------------
# Helper: build synthetic LOB snapshots
# ---------------------------------------------------------------------------


def _snap(ts: datetime, mid: float, bid_pressure: float, ask_pressure: float) -> dict:
    """Construct one LOB snapshot dict."""
    return {
        "ts": ts,
        "mid_price": mid,
        "bid_sizes": [bid_pressure],
        "ask_sizes": [ask_pressure],
    }


def _series(
    prices: list[float], pressures: list[tuple[float, float]], start: datetime | None = None, step_s: int = 1
) -> list[dict]:
    """Build a synthetic snapshot series given price + (bid, ask) pressure pairs."""
    start = start or datetime(2026, 5, 15, tzinfo=UTC)
    assert len(prices) == len(pressures), "prices and pressures must align"
    return [
        _snap(start + timedelta(seconds=i * step_s), p, b, a)
        for i, (p, (b, a)) in enumerate(zip(prices, pressures, strict=True))
    ]


# ---------------------------------------------------------------------------
# Strategy mechanics
# ---------------------------------------------------------------------------


class TestEntryAndExitMechanics:
    def test_no_signal_no_trades(self) -> None:
        """Balanced book + no price movement = zero trades."""
        snaps = _series(
            prices=[100.0] * 50,
            pressures=[(1.0, 1.0)] * 50,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(entry_threshold=0.40),
        )
        assert result.trades == []

    def test_long_entry_on_strong_bid_pressure(self) -> None:
        """Imbalance 0.6 (above default 0.4 threshold) triggers LONG."""
        # Snap 0 triggers entry; snaps 1+ have neutral imbalance → exit
        snaps = _series(
            prices=[100.0, 100.5] + [100.5] * 12,
            pressures=[(8.0, 2.0), (1.0, 1.0)] + [(1.0, 1.0)] * 12,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(entry_threshold=0.40, exit_threshold=0.10),
        )
        assert len(result.trades) >= 1
        first = result.trades[0]
        assert first.side == "long"
        assert first.entry_idx == 0
        assert first.exit_reason in ("imbalance_reversion", "end_of_data")

    def test_short_entry_on_strong_ask_pressure(self) -> None:
        """Imbalance -0.6 triggers SHORT."""
        snaps = _series(
            prices=[100.0, 99.5] + [99.5] * 12,
            pressures=[(2.0, 8.0), (1.0, 1.0)] + [(1.0, 1.0)] * 12,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(),
        )
        assert len(result.trades) >= 1
        assert result.trades[0].side == "short"

    def test_no_entry_below_threshold(self) -> None:
        """Imbalance 0.3 (below default 0.4 threshold) does NOT trigger."""
        snaps = _series(
            prices=[100.0] * 12,
            pressures=[(1.3, 0.7)] * 12,  # I = 0.3
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(entry_threshold=0.40),
        )
        assert result.trades == []


class TestExitConditions:
    def test_stop_loss_long(self) -> None:
        """LONG position stops out when mid drops by stop_loss_pct."""
        snaps = _series(
            prices=[100.0, 99.0] + [99.0] * 12,
            pressures=[(8.0, 2.0), (8.0, 2.0)] + [(1.0, 1.0)] * 12,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(stop_loss_pct=0.003),
        )
        assert len(result.trades) >= 1
        assert result.trades[0].exit_reason == "stop_loss"
        assert result.trades[0].pnl < 0

    def test_stop_loss_short(self) -> None:
        """SHORT position stops out when mid rises by stop_loss_pct."""
        snaps = _series(
            prices=[100.0, 101.0] + [101.0] * 12,
            pressures=[(2.0, 8.0), (2.0, 8.0)] + [(1.0, 1.0)] * 12,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(stop_loss_pct=0.003),
        )
        assert len(result.trades) >= 1
        assert result.trades[0].exit_reason == "stop_loss"
        assert result.trades[0].pnl < 0

    def test_time_barrier(self) -> None:
        """Position closes at max_holding_bars regardless of imbalance."""
        # Strong sustained buy pressure → entry + no reversion + no stop
        # → must exit at time barrier
        n_bars = 10
        snaps = _series(
            prices=[100.0] * (n_bars + 1),  # flat price, no stop/profit
            pressures=[(8.0, 2.0)] * (n_bars + 1),  # sustained imbalance
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(max_holding_bars=5),
        )
        assert len(result.trades) >= 1
        assert result.trades[0].exit_reason == "time_barrier"
        # entry at 0, exit at entry+5
        assert result.trades[0].exit_idx == result.trades[0].entry_idx + 5

    def test_imbalance_reversion_exit(self) -> None:
        """Position exits when |I| drops below exit_threshold."""
        snaps = _series(
            prices=[100.0] * 12,
            pressures=[(8.0, 2.0), (1.05, 0.95)] + [(1.0, 1.0)] * 10,
            # Snap 0: I=0.6 (enter)
            # Snap 1: I=0.05 (below 0.10 exit threshold → exit)
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(exit_threshold=0.10),
        )
        assert len(result.trades) >= 1
        assert result.trades[0].exit_reason == "imbalance_reversion"


class TestSizing:
    def test_position_sized_to_equity_fraction(self) -> None:
        """qty * entry_px ≈ equity * position_pct."""
        snaps = _series(
            prices=[100.0] * 12,
            pressures=[(8.0, 2.0)] + [(1.0, 1.0)] * 11,
        )
        params = OrderImbalanceParams(position_pct=0.02)
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=params,
            initial_capital=100_000.0,
        )
        assert len(result.trades) >= 1
        notional_at_entry = result.trades[0].quantity * result.trades[0].entry_price
        # 2% of $100k = $2k notional
        assert notional_at_entry == pytest.approx(2000.0, rel=0.01)


class TestEdgeCases:
    def test_empty_input(self) -> None:
        result = backtest_order_imbalance(
            snapshots=[],
            params=OrderImbalanceParams(),
        )
        assert result.trades == []
        assert result.final_equity == 100_000.0
        assert result.win_rate == 0.0

    def test_short_input_no_trades(self) -> None:
        snaps = _series(
            prices=[100.0] * 5,
            pressures=[(8.0, 2.0)] * 5,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(),
        )
        # Under MIN snapshot floor (10), returns empty result
        assert result.trades == []

    def test_zero_mid_skips_snapshot(self) -> None:
        """Defensive: zero or negative mid is skipped without crash."""
        snaps = _series(
            prices=[100.0, 0.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0],
            pressures=[(8.0, 2.0)] * 11,
        )
        result = backtest_order_imbalance(
            snapshots=snaps,
            params=OrderImbalanceParams(),
        )
        # Doesn't crash; trades may happen at non-zero-mid snapshots
        assert result is not None
