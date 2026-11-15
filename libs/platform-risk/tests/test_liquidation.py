"""Tests for the leveraged-position liquidation / margin model.

These pin the behaviour the backtest + leverage-research layer was missing:
a leveraged loss cannot exceed the posted margin (return floored at -100%),
intrabar liquidation is irreversible, and a drawdown is bounded to [0, 1].

Reference: Binance USDⓈ-M isolated-margin liquidation
(liq when loss ≈ initial_margin − maintenance_margin).
"""

from __future__ import annotations

import pytest

from platform_risk.liquidation import (
    is_liquidated,
    leveraged_trade_return,
    liquidation_price,
    max_drawdown_fraction,
)

pytestmark = pytest.mark.unit


# --- liquidation_price -----------------------------------------------------


def test_liquidation_price_long_10x() -> None:
    # long liq ≈ entry × (1 − 1/L + mmr) = 100 × (1 − 0.1 + 0.005)
    assert liquidation_price(
        entry_price=100.0, leverage=10.0, side="long", maintenance_margin_rate=0.005
    ) == pytest.approx(90.5)


def test_liquidation_price_short_10x() -> None:
    # short liq ≈ entry × (1 + 1/L − mmr) = 100 × (1 + 0.1 − 0.005)
    assert liquidation_price(
        entry_price=100.0, leverage=10.0, side="short", maintenance_margin_rate=0.005
    ) == pytest.approx(109.5)


def test_higher_leverage_moves_long_liq_closer_to_entry() -> None:
    low_lev = liquidation_price(entry_price=100.0, leverage=2.0, side="long", maintenance_margin_rate=0.005)
    high_lev = liquidation_price(entry_price=100.0, leverage=20.0, side="long", maintenance_margin_rate=0.005)
    assert high_lev > low_lev  # 20x liquidates after a much smaller drop


def test_liquidation_price_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        liquidation_price(entry_price=0.0, leverage=10.0, side="long")
    with pytest.raises(ValueError):
        liquidation_price(entry_price=100.0, leverage=0.0, side="long")
    with pytest.raises(ValueError):
        liquidation_price(entry_price=100.0, leverage=10.0, side="sideways")


# --- is_liquidated ---------------------------------------------------------


def test_long_liquidated_when_low_breaches_liq_price() -> None:
    # 10x long from 100 → liq 90.5; a bar low of 90 breaches it.
    assert is_liquidated(entry_price=100.0, extreme_price=90.0, leverage=10.0, side="long") is True


def test_long_not_liquidated_when_low_stays_above() -> None:
    assert is_liquidated(entry_price=100.0, extreme_price=91.0, leverage=10.0, side="long") is False


def test_short_liquidated_when_high_breaches_liq_price() -> None:
    # 10x short from 100 → liq 109.5; a bar high of 110 breaches it.
    assert is_liquidated(entry_price=100.0, extreme_price=110.0, leverage=10.0, side="short") is True


# --- leveraged_trade_return ------------------------------------------------


def test_profit_long_scales_with_leverage() -> None:
    # +10% move at 10x, no liquidation → +100% on margin.
    r = leveraged_trade_return(entry_price=100.0, exit_price=110.0, leverage=10.0, side="long", worst_price=100.0)
    assert r == pytest.approx(1.0)


def test_loss_is_floored_at_minus_one() -> None:
    # exit −50% at 10x would be −5.0 naively; capped at −1.0 (you only lose margin).
    r = leveraged_trade_return(entry_price=100.0, exit_price=50.0, leverage=10.0, side="long", worst_price=50.0)
    assert r == pytest.approx(-1.0)


def test_intrabar_liquidation_is_irreversible() -> None:
    # KEY realism case: bar low 89 breaches the 90.5 liq even though the
    # candle CLOSES back at 100. The position was force-closed at -100%
    # before any recovery — the old cumsum model wrongly kept it alive.
    r = leveraged_trade_return(entry_price=100.0, exit_price=100.0, leverage=10.0, side="long", worst_price=89.0)
    assert r == pytest.approx(-1.0)


def test_no_liquidation_when_worst_price_safe() -> None:
    # Flat trade, worst price never breaches → return is ~0 (minus cost).
    r = leveraged_trade_return(entry_price=100.0, exit_price=100.0, leverage=10.0, side="long", worst_price=95.0)
    assert r == pytest.approx(0.0)


def test_round_trip_cost_reduces_return() -> None:
    # 30 bps round-trip on notional at 10x = 30 bps × 10 = 3% off the margin return.
    r = leveraged_trade_return(
        entry_price=100.0, exit_price=100.0, leverage=10.0, side="long", worst_price=99.0, cost_frac=0.003
    )
    assert r == pytest.approx(-0.03)


def test_short_profit_on_price_drop() -> None:
    r = leveraged_trade_return(entry_price=100.0, exit_price=95.0, leverage=5.0, side="short", worst_price=100.0)
    assert r == pytest.approx(0.25)  # +5% drop × 5x


# --- max_drawdown_fraction -------------------------------------------------


def test_max_drawdown_monotonic_increase_is_zero() -> None:
    assert max_drawdown_fraction([100.0, 110.0, 120.0]) == pytest.approx(0.0)


def test_max_drawdown_partial() -> None:
    # peak 100 → trough 80 = 20% DD
    assert max_drawdown_fraction([100.0, 80.0, 90.0]) == pytest.approx(0.20)


def test_max_drawdown_full_ruin_is_one() -> None:
    # equity hits zero → 100% DD, never more.
    assert max_drawdown_fraction([100.0, 50.0, 0.0]) == pytest.approx(1.0)


def test_max_drawdown_never_exceeds_one_even_with_negative_equity() -> None:
    # A buggy negative-equity input (the old cumsum-through-ruin artifact)
    # must still clamp to 100% — you cannot lose more than everything.
    assert max_drawdown_fraction([100.0, -3578.0]) == pytest.approx(1.0)


def test_max_drawdown_empty_and_single_are_zero() -> None:
    assert max_drawdown_fraction([]) == pytest.approx(0.0)
    assert max_drawdown_fraction([100.0]) == pytest.approx(0.0)
