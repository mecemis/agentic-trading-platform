"""Ollama (local LLM) implementation of :class:`LLMClient`.

Free, local, no API key. Uses Ollama's ``/api/chat`` with ``format`` set to the
JSON schema (Ollama structured outputs) so the model returns schema-conforming
JSON; falls back to tolerant extraction if a returned string still has stray
prose. HTTP client is injected for testability.

Well-suited to shadow mode: the whole point is to measure whether a cheap model's
reduce-only flags are calibrated (Brier) before they ever bear capital.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from llm_research_svc.llm.base import LLMResult
from llm_research_svc.llm.cli_client import _extract_json
from platform_observability import get_logger

logger = get_logger(__name__)


class OllamaClient:
    """Structured-output client backed by a local Ollama server."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        timeout_s: int = 120,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._client = client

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
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": f"{user}\n\nRespond with ONLY a JSON object for '{tool_name}' matching the schema.",
                },
            ],
            "format": input_schema,  # Ollama structured outputs (JSON schema)
            "stream": False,
            "options": {"num_predict": max_tokens, "temperature": 0},
        }

        client = self._client or httpx.AsyncClient(timeout=self._timeout_s)
        close = self._client is None
        try:
            resp = await client.post(f"{self._base_url}/api/chat", json=payload)
            resp.raise_for_status()
            body = resp.json()
        finally:
            if close:
                await client.aclose()

        content = body.get("message", {}).get("content", "")
        try:
            data = json.loads(content)
            if not isinstance(data, dict):
                raise ValueError("content JSON was not an object")
        except (json.JSONDecodeError, ValueError):
            data = _extract_json(content)  # tolerant fallback

        return LLMResult(
            data=data,
            model_id=model,
            input_tokens=int(body.get("prompt_eval_count", 0) or 0),
            output_tokens=int(body.get("eval_count", 0) or 0),
            cost_usd=0.0,  # local model -> free
            raw=content,
        )
