"""Re-export of the shared bot-plan contract.

The contract lives in ``platform_models.bot_plan`` because it is the shared
language between this service (which *proposes* plans) and chart-bot-svc
(which *stores and executes* operator-activated plans). This module keeps
the package-local import path stable; add nothing producer-specific here —
producer concerns belong in ``planner``/``presets``.
"""

from __future__ import annotations

from platform_models.bot_plan import (
    BOT_PLAN_DISCLAIMER,
    MAX_PLAN_DEVIATION,
    TEMPLATE_ENTRY_STYLE,
    TEMPLATE_EXIT_STYLE,
    AdaptationEnvelope,
    BotTemplate,
    BotTradePlan,
    EntryStyle,
    EntryTranche,
    ExitStyle,
    ExitTranche,
    PlanHorizon,
    PlanViolation,
    StopKind,
    StopPlan,
    TradeSide,
    bot_trade_plan_json_schema,
    entry_is_breakout,
    freeform_plan_json_schema,
    net_reward_risk,
    plan_enters_breakout,
    uses_trailing_exit,
    validate_plan,
    weighted_entry_price,
    weighted_exit_price,
)

__all__ = [
    "BOT_PLAN_DISCLAIMER",
    "MAX_PLAN_DEVIATION",
    "AdaptationEnvelope",
    "BotTemplate",
    "BotTradePlan",
    "EntryTranche",
    "ExitTranche",
    "PlanHorizon",
    "PlanViolation",
    "StopKind",
    "StopPlan",
    "TEMPLATE_ENTRY_STYLE",
    "TEMPLATE_EXIT_STYLE",
    "EntryStyle",
    "ExitStyle",
    "TradeSide",
    "bot_trade_plan_json_schema",
    "entry_is_breakout",
    "freeform_plan_json_schema",
    "net_reward_risk",
    "plan_enters_breakout",
    "uses_trailing_exit",
    "validate_plan",
    "weighted_entry_price",
    "weighted_exit_price",
]
