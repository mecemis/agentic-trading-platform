"""AI-proposed laddered trade plans for chart-activated bots.

Operator tooling on the *proposal* side of the chart-bot feature
(``docs/plans/2026-07-10-chart-ai-bots-plan.md``): one operator click →
one structured LLM call → one server-validated ``BotTradePlan``. Unlike
``market_analysis`` (whose contract deliberately cannot express a trade
instruction), this package's contract IS a trade instruction — which is
exactly why it is fail-closed: a plan that violates any structural check
(ladder monotonicity, weight sums, stop placement, reward/risk floor,
price-deviation clamp) is REJECTED, falling back to a deterministic plan
built from the chart's computed levels when possible.

Nothing here executes. Execution belongs to chart-bot-svc, which runs an
operator-activated plan deterministically and routes every tranche intent
through the synchronous risk engine. The adaptation envelope attached to
each proposal is preset-derived (operator-approved bounds), never LLM
output.
"""

from __future__ import annotations

from llm_research_svc.bot_plan.api import (
    BotPlanContext,
    init_bot_plan_api,
    router,
)

__all__ = ["BotPlanContext", "init_bot_plan_api", "router"]
