"""Approximate USD pricing per model, for the cost metric.

Advisory only: nothing is billed against these numbers. Prices are USD per
million tokens. Cache writes use the 5-minute TTL (1.25x the input price).
Models without an entry cost 0: local Ollama, the Claude CLI's model aliases
(subscription), and OpenAI-compatible models until a price is added here.
"""

from __future__ import annotations

from dataclasses import dataclass

_PER_MTOK = 1_000_000
_CACHE_WRITE_MULTIPLIER = 1.25


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: float

    @property
    def cache_write(self) -> float:
        return self.input * _CACHE_WRITE_MULTIPLIER


#: Prefix -> price. The longest matching prefix wins, so a dated or suffixed id
#: still resolves to its family.
_PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": ModelPrice(input=4.00, output=20.00, cache_read=0.20),
    "claude-sonnet-5-5": ModelPrice(input=2.00, output=10.00, cache_read=0.10),
    "claude-haiku-5-5": ModelPrice(input=0.10, output=0.50, cache_read=0.01),
}


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Token counts for one call. ``input_tokens`` includes the cached ones."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def uncached_input_tokens(self) -> int:
        return max(self.input_tokens - self.cache_read_tokens - self.cache_write_tokens, 0)


def price_for(model: str) -> ModelPrice | None:
    """Price entry for ``model``, or None when the model is free or unknown."""
    matches = [prefix for prefix in _PRICES if model.startswith(prefix)]
    if not matches:
        return None
    return _PRICES[max(matches, key=len)]


def estimate_cost_usd(model: str, usage: TokenUsage) -> float:
    """Best-effort USD cost of one call."""
    price = price_for(model)
    if price is None:
        return 0.0
    return (
        usage.uncached_input_tokens * price.input
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
        + usage.output_tokens * price.output
    ) / _PER_MTOK
