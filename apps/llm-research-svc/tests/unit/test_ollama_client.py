"""Unit tests for the Ollama LLM client (httpx MockTransport, no server)."""

from __future__ import annotations

import json

import httpx
import pytest
from llm_research_svc.llm.ollama_client import OllamaClient


def _schema() -> dict:
    return {"type": "object", "properties": {"confidence": {"type": "number"}}}


async def _call(client: OllamaClient):
    return await client.structured_call(
        system="sys",
        user="usr",
        tool_name="classify",
        input_schema=_schema(),
        model="qwen2.5:14b",
        max_tokens=256,
    )


async def test_parses_structured_content_and_usage():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "message": {"content": json.dumps({"confidence": 0.7})},
                "prompt_eval_count": 10,
                "eval_count": 5,
            },
        )

    client = OllamaClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    result = await _call(client)

    assert result.data == {"confidence": 0.7}
    assert result.model_id == "qwen2.5:14b"
    assert result.input_tokens == 10 and result.output_tokens == 5
    assert result.cost_usd == 0.0  # local -> free
    # Sends the JSON schema as `format` + the model to /api/chat.
    assert captured["url"].endswith("/api/chat")
    assert captured["body"]["format"] == _schema()
    assert captured["body"]["model"] == "qwen2.5:14b"


async def test_tolerates_content_with_prose_wrapping():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": 'ok: {"confidence": 0.4} done'}})

    client = OllamaClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    result = await _call(client)
    assert result.data == {"confidence": 0.4}


async def test_http_error_propagates():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    client = OllamaClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.HTTPStatusError):
        await _call(client)
