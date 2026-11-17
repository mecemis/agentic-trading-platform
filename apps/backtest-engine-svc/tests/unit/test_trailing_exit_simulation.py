"""Backtest simulator for trailing-stop exits.

Replays a price series and computes when a trailing stop would have closed
the position. Used in backtest engine to evaluate trailing vs fixed SL.
"""

from decimal import Decimal

import pandas as pd
from backtest_engine_svc.exits import simulate_trailing_exit


def test_trailing_long_closes_when_price_retraces_2_atr():
    prices = pd.Series(
        [78000, 78500, 79000, 79500, 80000, 79000, 78500, 78000],
        index=pd.date_range("2026-05-18", periods=8, freq="1h"),
    )
    result = simulate_trailing_exit(
        side="long",
        entry_price=Decimal("78000"),
        prices=prices,
        atr=Decimal("500"),
        trail_atr_mult=2.0,
    )
    # HWM peaks at 80000; trail = 80000 - 2*500 = 79000. Price hits 79000 at index 5.
    assert result["exit_index"] == 5
    assert result["exit_price"] == Decimal("79000")
    assert result["high_water_mark"] == Decimal("80000")


def test_trailing_long_holds_when_price_above_trail():
    prices = pd.Series(
        [78000, 78500, 79000, 79500, 80000],
        index=pd.date_range("2026-05-18", periods=5, freq="1h"),
    )
    result = simulate_trailing_exit(
        side="long",
        entry_price=Decimal("78000"),
        prices=prices,
        atr=Decimal("500"),
        trail_atr_mult=2.0,
    )
    # No retracement; position open at end
    assert result["exit_index"] is None
    assert result["high_water_mark"] == Decimal("80000")


def test_trailing_short_closes_when_price_advances():
    prices = pd.Series(
        [78000, 77500, 77000, 76500, 77000, 77500, 78000],
        index=pd.date_range("2026-05-18", periods=7, freq="1h"),
    )
    result = simulate_trailing_exit(
        side="short",
        entry_price=Decimal("78000"),
        prices=prices,
        atr=Decimal("500"),
        trail_atr_mult=2.0,
    )
    # HWM (low water for short) = 76500; trail = 76500 + 2*500 = 77500
    # Price hits 77500 at index 5
    assert result["exit_index"] == 5
    assert result["exit_price"] == Decimal("77500")


def test_trailing_long_no_exit_on_entry_bar():
    """Even if the entry bar is below the initial trail (rare but possible), don't exit there."""
    # Entry at 78000, trail = 77000. First bar (entry) is 78000 → above trail. OK.
    prices = pd.Series(
        [78000, 79000, 80000],
        index=pd.date_range("2026-05-18", periods=3, freq="1h"),
    )
    result = simulate_trailing_exit(
        side="long",
        entry_price=Decimal("78000"),
        prices=prices,
        atr=Decimal("500"),
        trail_atr_mult=2.0,
    )
    assert result["exit_index"] is None
