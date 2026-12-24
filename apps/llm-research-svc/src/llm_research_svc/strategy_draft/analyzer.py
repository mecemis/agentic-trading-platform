"""One draft: ask the model, validate its reply, retry once with the problems."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from platform_llm.base import LLMClient
from platform_strategies.families import STRATEGY_INTERVALS
from platform_strategies.rules import RuleSet, describe, validate_rules

from llm_research_svc.strategy_draft.models import DraftRequest, DraftResponse
from llm_research_svc.strategy_draft.prompts import TOOL_NAME, system_prompt, tool_schema, user_prompt
from platform_observability import get_logger

logger = get_logger(__name__)

BackendResolver = Callable[[str | None, str | None], Awaitable[tuple[LLMClient, str, str]]]
_SYMBOL = re.compile(r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$")
_MAX_TOKENS = 2000
_MAX_NOTES = 10


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v)[:300] for v in value if str(v).strip()][:_MAX_NOTES]


def _check(reply: dict[str, Any], request: DraftRequest) -> tuple[dict[str, Any], list[str]]:
    """The draft the reply describes, with the user's own picks applied, and its problems."""
    name = str(reply.get("name") or "").strip()[:120]
    symbol = request.symbol or str(reply.get("symbol") or "")
    interval = request.interval or str(reply.get("interval") or "")
    rules = reply.get("rules")
    problems = [] if name else ["name: required"]
    if not _SYMBOL.match(symbol):
        problems.append(f"symbol: {symbol!r} is not like BTC-USDT")
    if interval not in STRATEGY_INTERVALS:
        problems.append(f"interval: {interval!r} must be one of {', '.join(STRATEGY_INTERVALS)}")
    if isinstance(rules, dict):
        problems += validate_rules(rules)
    else:
        problems.append("rules: required")
    draft = {"name": name, "symbol": symbol, "interval": interval, "parameters": rules}
    return draft, problems


class StrategyDrafter:
    def __init__(self, *, resolve_backend: BackendResolver) -> None:
        self._resolve_backend = resolve_backend

    async def draft(self, request: DraftRequest) -> DraftResponse:
        llm, model, backend = await self._resolve_backend(request.backend, request.model)
        problems: list[str] | None = None
        cost = 0.0
        for attempt in (1, 2):
            result = await llm.structured_call(
                system=system_prompt(),
                user=user_prompt(request, problems),
                tool_name=TOOL_NAME,
                input_schema=tool_schema(),
                model=model,
                max_tokens=_MAX_TOKENS,
            )
            cost += result.cost_usd or 0.0
            model = result.model_id or model
            draft, problems = _check(result.data, request)
            logger.info("strategy_draft_attempt", attempt=attempt, backend=backend, problems=len(problems))
            if not problems:
                rules = RuleSet.model_validate(draft["parameters"])
                return DraftResponse(
                    ok=True,
                    draft=draft,
                    lines=describe(rules, request.language),
                    assumptions=_strings(result.data.get("assumptions")),
                    unsupported=_strings(result.data.get("unsupported")),
                    backend=backend,
                    model=model,
                    cost_usd=cost,
                )
        return DraftResponse(ok=False, problems=problems or [], backend=backend, model=model, cost_usd=cost)
