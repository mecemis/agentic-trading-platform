"""Unit tests for ExposureTracker — the risk-engine's fill accountant.

Covers the pure logic in ``apply_fill`` / ``_aggregates``. NATS + DB
integration is covered indirectly by the e2e rerun in
``tests/integration/test_supervised_testnet_loop.py``; this file
exercises only the in-memory ledger so it stays fast and deterministic.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from risk_engine_svc.exposure import ExposureTracker


@pytest.fixture
def tracker() -> ExposureTracker:
    """A fresh tracker with no NATS / DB wiring (we only call ``apply_fill``)."""

    class _NoopState:
        async def set_exposure(self, *args: object, **kwargs: object) -> None:
            return None

    return ExposureTracker(state_manager=_NoopState())  # type: ignore[arg-type]


# ----------------------------------------------------------------------
# Single-symbol open / add / close
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_first_buy_opens_one_position(tracker: ExposureTracker) -> None:
    open_count, gross, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    assert open_count == 1
    # gross = |0.003| * 78000 = 234
    assert gross == pytest.approx(234.0)
    # net = +0.003 * 78000 = +234 (long)
    assert net == pytest.approx(234.0)


@pytest.mark.unit
def test_subsequent_buy_same_symbol_does_not_increase_count(
    tracker: ExposureTracker,
) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    open_count, gross, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.002"),
        fill_price=Decimal("80000"),
    )
    # Still one open symbol, qty=0.005 marked at the latest price (80000)
    assert open_count == 1
    assert gross == pytest.approx(0.005 * 80000)
    assert net == pytest.approx(0.005 * 80000)


@pytest.mark.unit
def test_sell_partial_keeps_position_open(tracker: ExposureTracker) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    open_count, gross, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="sell",
        filled_quantity=Decimal("0.001"),
        fill_price=Decimal("79000"),
    )
    # Remaining 0.002 long, marked at 79000
    assert open_count == 1
    assert gross == pytest.approx(0.002 * 79000)
    assert net == pytest.approx(0.002 * 79000)


@pytest.mark.unit
def test_sell_full_closes_position(tracker: ExposureTracker) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    open_count, gross, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="sell",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("79500"),
    )
    assert open_count == 0
    assert gross == 0.0
    assert net == 0.0


@pytest.mark.unit
def test_sell_flips_long_to_short(tracker: ExposureTracker) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    open_count, gross, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="sell",
        filled_quantity=Decimal("0.005"),
        fill_price=Decimal("79000"),
    )
    # Net signed qty = +0.003 - 0.005 = -0.002 (short).
    assert open_count == 1
    assert gross == pytest.approx(0.002 * 79000)  # absolute exposure
    assert net == pytest.approx(-0.002 * 79000)  # negative because short


# ----------------------------------------------------------------------
# Multi-symbol & multi-environment isolation
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_distinct_symbols_count_separately(tracker: ExposureTracker) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    open_count, _, _ = tracker.apply_fill(
        environment="shadow",
        symbol="ETH-USDT",
        side="buy",
        filled_quantity=Decimal("0.06"),
        fill_price=Decimal("3000"),
    )
    assert open_count == 2


@pytest.mark.unit
def test_aggregates_are_per_environment(tracker: ExposureTracker) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    open_count_paper, gross_paper, net_paper = tracker.apply_fill(
        environment="paper",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.001"),
        fill_price=Decimal("78000"),
    )
    # Asking for paper aggregates only sees the paper fill.
    assert open_count_paper == 1
    assert gross_paper == pytest.approx(0.001 * 78000)
    # The shadow ledger is untouched by the paper fill — pull it directly
    # via _aggregates to confirm separation.
    open_count_shadow, gross_shadow, _ = tracker._aggregates("shadow")
    assert open_count_shadow == 1
    assert gross_shadow == pytest.approx(0.003 * 78000)


# ----------------------------------------------------------------------
# Boundary / error handling
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_concurrent_positions_cap_actually_binds(tracker: ExposureTracker) -> None:
    """Reproduces the bug behind the user's testnet rerun requirement.

    With MAX_CONCURRENT_POSITIONS=2, the gate must reject a fill on a
    third symbol once two are open. The check is read-only against
    risk_state.open_position_count — so as long as ``apply_fill``
    returns 3 when three distinct symbols carry non-zero positions,
    the cap will bind.
    """
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    tracker.apply_fill(
        environment="shadow",
        symbol="ETH-USDT",
        side="buy",
        filled_quantity=Decimal("0.06"),
        fill_price=Decimal("3000"),
    )
    open_count, _, _ = tracker.apply_fill(
        environment="shadow",
        symbol="SOL-USDT",
        side="buy",
        filled_quantity=Decimal("1.0"),
        fill_price=Decimal("160"),
    )
    assert open_count == 3, "Three distinct symbols with non-zero positions must be counted as three open positions."


@pytest.mark.unit
def test_negative_quantity_rejected(tracker: ExposureTracker) -> None:
    with pytest.raises(ValueError):
        tracker.apply_fill(
            environment="shadow",
            symbol="BTC-USDT",
            side="buy",
            filled_quantity=Decimal("-0.001"),
            fill_price=Decimal("78000"),
        )


@pytest.mark.unit
def test_unknown_side_rejected(tracker: ExposureTracker) -> None:
    with pytest.raises(ValueError):
        tracker.apply_fill(
            environment="shadow",
            symbol="BTC-USDT",
            side="hodl",
            filled_quantity=Decimal("0.001"),
            fill_price=Decimal("78000"),
        )


@pytest.mark.unit
def test_side_is_case_insensitive(tracker: ExposureTracker) -> None:
    # Live-execution-svc lowercases ``side`` before publishing, but
    # we accept upper/mixed too defensively.
    open_count, _, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="BUY",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    assert open_count == 1
    assert net == pytest.approx(0.003 * 78000)


@pytest.mark.unit
def test_dust_position_does_not_count_open(tracker: ExposureTracker) -> None:
    """Positions below ``_QUANTITY_EPSILON`` are treated as flat.

    Without this, a buy + sell with float-noise residual would leave
    open_position_count permanently at 1 after the operator clearly
    closed the position.
    """
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.001"),
        fill_price=Decimal("78000"),
    )
    # Dust mismatch (less than _QUANTITY_EPSILON away from full close)
    open_count, gross, net = tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="sell",
        filled_quantity=Decimal("0.000999999999"),
        fill_price=Decimal("79000"),
    )
    assert open_count == 0
    assert gross == 0.0
    assert net == 0.0


@pytest.mark.unit
def test_reset_clears_state(tracker: ExposureTracker) -> None:
    tracker.apply_fill(
        environment="shadow",
        symbol="BTC-USDT",
        side="buy",
        filled_quantity=Decimal("0.003"),
        fill_price=Decimal("78000"),
    )
    tracker.reset()
    open_count, gross, net = tracker._aggregates("live")
    assert (open_count, gross, net) == (0, 0.0, 0.0)
