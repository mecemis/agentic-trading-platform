"""LLM client protocol + a deterministic mock for tests.

The classifier depends only on :class:`LLMClient` (a Protocol), so the
Anthropic implementation, the cache wrapper, and the test mock are fully
interchangeable. ``structured_call`` forces the model to return JSON
matching ``input_schema`` (via tool-use on real providers), so the caller
always gets a dict — never free text to parse.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class LLMResult:
    """Structured result of one LLM call."""

    data: dict[str, Any]
    model_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    raw: str = ""


class LLMClient(Protocol):
    """Provider-agnostic structured-output interface."""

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
        """Return a structured dict conforming to ``input_schema``."""
        ...


@dataclass
class MockLLMClient:
    """Deterministic LLM for tests.

    Returns queued ``responses`` (dicts) in order, one per call, and records
    every call for assertions. Raises if it runs out of scripted responses.
    """

    responses: list[dict[str, Any]] = field(default_factory=list)
    model_id: str = "mock-model"
    calls: list[dict[str, Any]] = field(default_factory=list)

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
        self.calls.append({"system": system, "user": user, "tool_name": tool_name, "model": model})
        if not self.responses:
            raise AssertionError("MockLLMClient ran out of scripted responses")
        data = self.responses.pop(0)
        return LLMResult(data=data, model_id=model or self.model_id, output_tokens=1)


def extract_json(text: str) -> dict[str, Any]:
    """Pull the first top-level JSON object out of model output (tolerant of
    prose / markdown fences)."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found in model output")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("model output JSON was not an object")
    return parsed
