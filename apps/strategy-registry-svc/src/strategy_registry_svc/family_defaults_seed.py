"""Family-defaults seed data.

Ships with Phase 1 of the order-management architecture. The values here come
directly from docs/superpowers/specs/2026-05-18-order-management-architecture-design.md
section 12 table.

How to use:
  - At service startup, ``family_defaults_seed.upsert_all(session)`` makes sure
    every row exists in ``strategies.strategy_family_defaults`` (idempotent
    INSERT ... ON CONFLICT DO NOTHING).
  - Operator can override post-seed via direct DB UPDATE; seed never overwrites
    existing rows on subsequent startups (only ensures presence).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from strategy_registry_svc.models import StrategyFamilyDefaults

FAMILY_DEFAULTS: list[dict[str, Any]] = [
    {
        "family": "funding_arb",
        "exit_method": "signal_flip_with_safety",
        "trail_atr_mult": None,
        "leverage_class_mod": 1.5,
        "time_stop_bars": 8,
        "notes": "Carry edge — exit on funding sign flip; wide SL only for safety",
    },
    {
        "family": "tsmom",
        "exit_method": "signal_flip_with_safety",
        "trail_atr_mult": None,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 168,
        "notes": (
            "Trend — hold until the return sign flips; wide SL only for safety. "
            "Carried trail_atr_mult=2.0 until 2026-08-23; calibration showed no "
            "multiplier beats no trail (0/24 walk-forward windows at 2.0, 77-92% "
            "of capital destroyed on every symbol). The trail replaced the "
            "signal-flip exit rather than supplementing it — see "
            "docs/research/2026-08-22-trail-atr-mult-calibration.md."
        ),
    },
    {
        "family": "momentum",
        "exit_method": "trailing_with_signal_flip",
        "trail_atr_mult": 1.5,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 24,
        "notes": "Momentum — tighter trail than tsmom, RSI/MACD signal-flip exit",
    },
    {
        "family": "breakout",
        "exit_method": "triple_barrier_with_trail",
        "trail_atr_mult": 2.0,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 24,
        "notes": "Breakout — full triple barrier with trailing component",
    },
    {
        "family": "mean_reversion",
        "exit_method": "triple_barrier",
        "trail_atr_mult": None,
        "leverage_class_mod": 0.5,
        "time_stop_bars": 12,
        "notes": "Mean-rev — TP at mean is the strategy purpose; no trailing",
    },
    {
        "family": "volume_spike_continuation",
        "exit_method": "triple_barrier",
        "trail_atr_mult": None,
        "leverage_class_mod": 0.7,
        "time_stop_bars": 12,
        "notes": "VSC — short-horizon event; tight SL+TP+time",
    },
    {
        "family": "pairs_trading",
        "exit_method": "spread_with_adf_break",
        "trail_atr_mult": None,
        "leverage_class_mod": 0.6,
        "time_stop_bars": 720,
        "notes": "Pairs — spread mean-reversion exit + ADF cointegration break",
    },
    {
        "family": "vol_expansion_breakout",
        "exit_method": "triple_barrier_with_trail",
        "trail_atr_mult": 2.0,
        "leverage_class_mod": 0.8,
        "time_stop_bars": 48,
        "notes": "Vol-expansion — triple barrier with trail",
    },
    {
        "family": "liquidation_cascade",
        "exit_method": "triple_barrier",
        "trail_atr_mult": None,
        "leverage_class_mod": 0.5,
        "time_stop_bars": 6,
        "notes": "Liquidation cascade — fast event; tight everything",
    },
    {
        "family": "perp_spot_basis",
        "exit_method": "spread_with_drift_break",
        "trail_atr_mult": None,
        "leverage_class_mod": 1.0,
        "time_stop_bars": 168,
        "notes": "Perp-spot basis — spread reversion + drift-break safety",
    },
]

GLOBAL_DEFAULT: dict[str, Any] = {
    "family": "_global_default",
    "exit_method": "fixed_sl_tp",
    "trail_atr_mult": None,
    "leverage_class_mod": 0.5,
    "time_stop_bars": 24,
    "notes": "Failsafe used when family is unknown — conservative, no trail, half leverage",
}


async def upsert_all(session: AsyncSession) -> int:
    """Idempotent upsert of all family-defaults rows. Returns number of rows touched.

    Uses ``INSERT ... ON CONFLICT DO NOTHING`` (not UPDATE) so operator overrides
    in the DB are preserved on subsequent service restarts.
    """
    table = StrategyFamilyDefaults.__table__
    all_rows = FAMILY_DEFAULTS + [GLOBAL_DEFAULT]
    stmt = insert(table).values(all_rows).on_conflict_do_nothing(index_elements=["family"])
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
