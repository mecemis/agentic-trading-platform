"""Cloudflare Workers AI implementation of :class:`LLMClient`.

Calls the Workers AI REST endpoint
(``/client/v4/accounts/{account_id}/ai/run/{model}``) with a chat-style
message list. JSON is requested via the prompt and extracted tolerantly —
``response_format`` support varies per hosted model, so the server-side
pydantic validation (with bounded retries) remains the real guard, exactly
as with the Ollama backend. HTTP client is injected for testability.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from llm_research_svc.llm.base import LLMResult
from llm_research_svc.llm.cli_client import _extract_json
from platform_observability import get_logger

logger = get_logger(__name__)

_API_BASE = "https://api.cloudflare.com/client/v4"


class CloudflareWorkersAiClient:
    """Structured-output client backed by Cloudflare Workers AI."""

    def __init__(
        self,
        *,
        account_id: str,
        api_token: str,
        timeout_s: int = 120,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._account_id = account_id
        self._api_token = api_token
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
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": (
                        f"{user}\n\nRespond with ONLY a single JSON object for '{tool_name}' "
                        f"that conforms to this JSON schema. No prose, no markdown fences:\n"
                        f"{json.dumps(input_schema)}"
                    ),
                },
            ],
            "max_tokens": max_tokens,
        }
        url = f"{_API_BASE}/accounts/{self._account_id}/ai/run/{model}"
        headers = {"Authorization": f"Bearer {self._api_token}"}

        client = self._client or httpx.AsyncClient(timeout=self._timeout_s)
        close = self._client is None
        try:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
        finally:
            if close:
                await client.aclose()

        if not body.get("success", False):
            errors = body.get("errors") or []
            raise RuntimeError(f"cloudflare workers ai error: {errors[:3]}")

        # Response shape varies per hosted model: legacy models return
        # ``result.response``; current chat models (llama-3.3, gpt-oss) are
        # OpenAI-compatible with ``result.choices[0].message.content``.
        result_obj = body.get("result") or {}
        content = result_obj.get("response", "")
        if not content:
            choices = result_obj.get("choices") or []
            if choices:
                content = (choices[0].get("message") or {}).get("content", "")
        if isinstance(content, dict):
            data: dict[str, Any] = content  # some models return the object directly
        else:
            try:
                data = json.loads(content)
                if not isinstance(data, dict):
                    raise ValueError("content JSON was not an object")
            except (json.JSONDecodeError, ValueError):
                data = _extract_json(str(content))  # tolerant fallback

        usage = result_obj.get("usage") or {}
        return LLMResult(
            data=data,
            model_id=model,
            input_tokens=int(usage.get("prompt_tokens", 0) or 0),
            output_tokens=int(usage.get("completion_tokens", 0) or 0),
            raw=content if isinstance(content, str) else json.dumps(content),
        )
