"""Tests for the delta-neutral REBALANCE planner (Lever #3, component-2 brain).

Pure planning: given a TARGET delta-neutral book (from plan_delta_neutral_book) and the
CURRENT paired positions, emit the order intents (spot + perp legs) to reach the target —
with a no-trade band so the legs (perp≈spot ⇒ tiny drift) don't churn. No I/O. The
execution leg (live-execution-svc) translates these intents into OrderRequests.
"""

from __future__ import annotations

import pytest

from platform_risk import (
    DeltaNeutralLeg,
    DeltaNeutralOrder,
    DeltaNeutralPosition,
    plan_rebalance,
)

pytestmark = pytest.mark.unit


def _leg(sym: str, q: float) -> DeltaNeutralLeg:
    return DeltaNeutralLeg(symbol=sym, spot_qty=q, perp_qty=q, notional=q * 100.0)


def test_open_from_flat_emits_matched_legs() -> None:
    orders = plan_rebalance(target=[_leg("BTC-USDT", 0.1)], current=[])
    assert isinstance(orders[0], DeltaNeutralOrder)
    by = {(o.leg, o.side): o for o in orders}
    assert by[("spot", "buy")].qty == pytest.approx(0.1)  # long spot
    assert by[("perp", "sell")].qty == pytest.approx(0.1)  # short perp
    assert all(o.reason == "open" for o in orders)
    # delta-neutral: spot long qty == perp short qty
    assert by[("spot", "buy")].qty == pytest.approx(by[("perp", "sell")].qty)


def test_close_to_flat_when_symbol_dropped() -> None:
    # symbol held but not in target (funding fell below floor) → fully exit
    orders = plan_rebalance(
        target=[],
        current=[DeltaNeutralPosition(symbol="BTC-USDT", spot_qty=0.1, perp_qty=0.1)],
    )
    by = {(o.leg, o.side): o for o in orders}
    assert by[("spot", "sell")].qty == pytest.approx(0.1)  # sell the long spot
    assert by[("perp", "buy")].qty == pytest.approx(0.1)  # cover the short perp
    assert all(o.reason == "close" for o in orders)


def test_within_band_is_noop() -> None:
    # 1% drift, 10% band → no orders (avoid churn)
    orders = plan_rebalance(
        target=[_leg("BTC-USDT", 0.1)],
        current=[DeltaNeutralPosition("BTC-USDT", spot_qty=0.099, perp_qty=0.101)],
        min_trade_frac=0.1,
    )
    assert orders == []


def test_rebalance_beyond_band() -> None:
    # spot 30% under target → buy the gap; perp 30% over target short → cover the gap
    orders = plan_rebalance(
        target=[_leg("BTC-USDT", 0.1)],
        current=[DeltaNeutralPosition("BTC-USDT", spot_qty=0.07, perp_qty=0.13)],
        min_trade_frac=0.1,
    )
    by = {(o.leg, o.side): o for o in orders}
    assert by[("spot", "buy")].qty == pytest.approx(0.03)
    assert by[("perp", "buy")].qty == pytest.approx(0.03)  # reduce short = buy perp
    assert all(o.reason == "rebalance" for o in orders)


def test_multi_symbol_open_and_drop() -> None:
    orders = plan_rebalance(
        target=[_leg("BTC-USDT", 0.1), _leg("ETH-USDT", 1.0)],
        current=[DeltaNeutralPosition("SOL-USDT", spot_qty=5.0, perp_qty=5.0)],  # held, now dropped
    )
    syms = {o.symbol for o in orders}
    assert syms == {"BTC-USDT", "ETH-USDT", "SOL-USDT"}
    sol = [o for o in orders if o.symbol == "SOL-USDT"]
    assert all(o.reason == "close" for o in sol)
    btc = [o for o in orders if o.symbol == "BTC-USDT"]
    assert all(o.reason == "open" for o in btc)


def test_no_orders_when_already_on_target() -> None:
    orders = plan_rebalance(
        target=[_leg("BTC-USDT", 0.1)],
        current=[DeltaNeutralPosition("BTC-USDT", spot_qty=0.1, perp_qty=0.1)],
    )
    assert orders == []
