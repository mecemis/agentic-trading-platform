"""Anthropic implementation of :class:`LLMClient`.

Uses the Messages API with a single forced tool call, which guarantees the
model returns JSON matching ``input_schema`` (no free-text parsing). Token
usage is turned into an approximate USD cost for the cost metric — advisory
only, not billed against anything.
"""

from __future__ import annotations

from typing import Any

from anthropic import AsyncAnthropic

from llm_research_svc.llm.base import LLMResult

# Approximate USD per 1M tokens (input, output). Advisory cost metric only;
# keep loosely in sync with pricing but do not depend on exactness.
_PRICING_PER_MTOK: dict[str, tuple[float, float]] = {
    "haiku": (1.0, 5.0),
    "sonnet": (3.0, 15.0),
    "opus": (5.0, 25.0),
}


def _estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Best-effort cost estimate from the token usage."""
    key = next((k for k in _PRICING_PER_MTOK if k in model), "sonnet")
    in_price, out_price = _PRICING_PER_MTOK[key]
    return (input_tokens / 1_000_000) * in_price + (output_tokens / 1_000_000) * out_price


class AnthropicClient:
    """Structured-output client backed by the Anthropic Messages API."""

    def __init__(self, *, api_key: str = "") -> None:
        # Empty api_key -> SDK falls back to ANTHROPIC_API_KEY env var.
        self._client = AsyncAnthropic(api_key=api_key) if api_key else AsyncAnthropic()

    async def structured_call(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        input_schema: dict[str, Any],
        model: str,
        max_tokens: int,
    ) -> LLMResult:
        resp = await self._client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=[
                {
                    "name": tool_name,
                    "description": f"Return the structured {tool_name} result.",
                    "input_schema": input_schema,
                }
            ],
            tool_choice={"type": "tool", "name": tool_name},
        )

        data: dict[str, Any] = {}
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                tool_input = getattr(block, "input", {})
                data = dict(tool_input) if isinstance(tool_input, dict) else {}
                break

        in_tok = getattr(resp.usage, "input_tokens", 0)
        out_tok = getattr(resp.usage, "output_tokens", 0)
        return LLMResult(
            data=data,
            model_id=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=_estimate_cost_usd(model, in_tok, out_tok),
        )
