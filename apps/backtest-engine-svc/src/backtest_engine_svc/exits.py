"""Exit-method simulators for the backtest engine.

These mirror the production watchdog behavior so backtest verdicts are
directly comparable to live behavior. Used by Phase 2 walk-forward validation.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

import pandas as pd


def simulate_trailing_exit(
    *,
    side: Literal["long", "short"],
    entry_price: Decimal,
    prices: pd.Series,
    atr: Decimal,
    trail_atr_mult: float,
) -> dict[str, Any]:
    """Replay a price series; return exit info or None if no exit.

    Returns:
        {
            "exit_index": int | None,        # positional index into prices, None if no exit
            "exit_price": Decimal | None,    # the trail price at the touch
            "high_water_mark": Decimal,      # max favorable price seen
        }

    Semantics:
      * HWM never retreats.
      * Same-bar HWM advance + trail recompute is allowed before the breach check.
      * No exit on the entry bar (index 0) — the position has just been opened.
    """
    distance = atr * Decimal(str(trail_atr_mult))
    hwm = entry_price
    if side == "long":
        trail = entry_price - distance
    else:
        trail = entry_price + distance

    for i, price in enumerate(prices):
        p = Decimal(str(price))
        # Update HWM first if favorable
        if side == "long" and p > hwm:
            hwm = p
            trail = hwm - distance
        elif side == "short" and p < hwm:
            hwm = p
            trail = hwm + distance
        # Don't exit on entry bar
        if i == 0:
            continue
        # Check breach (post-HWM-update — same bar can both update HWM and breach)
        if side == "long" and p <= trail:
            return {"exit_index": i, "exit_price": trail, "high_water_mark": hwm}
        if side == "short" and p >= trail:
            return {"exit_index": i, "exit_price": trail, "high_water_mark": hwm}

    return {"exit_index": None, "exit_price": None, "high_water_mark": hwm}
