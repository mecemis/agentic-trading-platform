"""Per-family exit defaults for ``strategies.strategy_family_defaults``.

At service startup ``upsert_all`` makes sure every row exists (idempotent
``INSERT ... ON CONFLICT DO NOTHING``), so an operator's later edit in the
database is never overwritten. The values are generic starting points, one
row per evaluator family plus a conservative fallback.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import CursorResult, Table
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from strategy_registry_svc.models import StrategyFamilyDefaults

FAMILY_DEFAULTS: list[dict[str, Any]] = [
    {
        "family": "momentum",
        "exit_method": "trailing_with_signal_flip",
        "trail_atr_mult": 2.0,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 24,
        "notes": "Momentum: trailing stop plus exit when the signal flips",
    },
    {
        "family": "trend_following",
        "exit_method": "trailing_with_signal_flip",
        "trail_atr_mult": 3.0,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 168,
        "notes": "Trend following: wide trailing stop, hold while the trend lasts",
    },
    {
        "family": "tsmom",
        "exit_method": "signal_flip_with_safety",
        "trail_atr_mult": None,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 168,
        "notes": "Time-series momentum: exit when the return sign flips; wide safety stop",
    },
    {
        "family": "breakout",
        "exit_method": "triple_barrier_with_trail",
        "trail_atr_mult": 2.0,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 24,
        "notes": "Breakout: profit target, stop and time barrier with a trailing component",
    },
    {
        "family": "mean_reversion",
        "exit_method": "triple_barrier",
        "trail_atr_mult": None,
        "leverage_class_mod": 0.5,
        "time_stop_bars": 12,
        "notes": "Mean reversion: take profit at the mean; no trailing stop",
    },
    {
        "family": "rules",
        "exit_method": "fixed_sl_tp",
        "trail_atr_mult": None,
        "leverage_class_mod": 0.5,
        "time_stop_bars": 24,
        "notes": "Described rules: the rule set's own stop and target, set at entry; half leverage",
    },
]

GLOBAL_DEFAULT: dict[str, Any] = {
    "family": "_global_default",
    "exit_method": "fixed_sl_tp",
    "trail_atr_mult": None,
    "leverage_class_mod": 0.5,
    "time_stop_bars": 24,
    "notes": "Fallback for an unknown family: fixed stop and target, half leverage",
}


async def upsert_all(session: AsyncSession) -> int:
    """Insert any missing family-defaults rows. Returns the number of rows touched.

    Uses ``INSERT ... ON CONFLICT DO NOTHING`` (not UPDATE) so operator edits
    in the database survive service restarts.
    """
    table = cast("Table", StrategyFamilyDefaults.__table__)
    all_rows = FAMILY_DEFAULTS + [GLOBAL_DEFAULT]
    stmt = insert(table).values(all_rows).on_conflict_do_nothing(index_elements=["family"])
    result = cast("CursorResult[Any]", await session.execute(stmt))
    await session.commit()
    return result.rowcount or 0
