"""The pre-LangChain Ollama client, kept only as the measurement baseline.

This is the hand-written ``httpx`` client the service used before the LLM layer
moved to LangChain. It asks Ollama for schema-shaped JSON through ``format``
but never checks the answer against the schema and never retries; whatever
comes back is handed to the caller. ``before_after.py`` runs it next to the
current :class:`~llm_research_svc.llm.langchain_client.LangChainClient` on the
same events. Nothing in the service imports it.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from llm_research_svc.llm.base import LLMResult, extract_json


class BaselineOllamaClient:
    """Structured-output client backed by a local Ollama server (pre-LangChain)."""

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
            "format": input_schema,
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
            data = extract_json(content)

        return LLMResult(
            data=data,
            model_id=model,
            input_tokens=int(body.get("prompt_eval_count", 0) or 0),
            output_tokens=int(body.get("eval_count", 0) or 0),
            cost_usd=0.0,
            raw=content,
        )
