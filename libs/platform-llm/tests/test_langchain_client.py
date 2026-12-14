"""LangChainClient: structured output, validation retries, refusals, cost and metrics."""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.exceptions import ModelRefusalError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from platform_llm.langchain_client import (
    BackendProfile,
    LangChainClient,
    ModelRefusedError,
    StructuredOutputError,
)
from platform_llm.metrics import llm_metrics
from platform_llm.pricing import TokenUsage, estimate_cost_usd

pytestmark = pytest.mark.unit

METRICS = llm_metrics("platform_llm_test_client")
llm_requests_total = METRICS.requests
llm_tokens_total = METRICS.tokens

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"label": {"type": "string"}, "confidence": {"type": "number"}},
    "required": ["label", "confidence"],
    "additionalProperties": False,
}


def _reply(text: str, *, refused: bool = False, cache_read: int = 0, cache_write: int = 0) -> AIMessage:
    return AIMessage(
        content=text,
        response_metadata={"stop_reason": "refusal" if refused else "end_turn"},
        usage_metadata={
            "input_tokens": 1000 + cache_read + cache_write,
            "output_tokens": 50,
            "total_tokens": 1050 + cache_read + cache_write,
            "input_token_details": {"cache_read": cache_read, "cache_creation": cache_write},
        },
    )


class _ScriptedChat(BaseChatModel):
    """Returns queued replies and parses them the way a JSON-schema provider would."""

    replies: list[AIMessage]
    seen: list[list[BaseMessage]] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self.replies.pop(0))])

    def with_structured_output(  # type: ignore[override]
        self, schema: Any, *, include_raw: bool = False, **kwargs: Any
    ) -> Runnable[Any, Any]:
        async def run(messages: list[BaseMessage]) -> dict[str, Any]:
            raw = await self.ainvoke(messages)
            if raw.response_metadata.get("stop_reason") == "refusal":
                return {"raw": raw, "parsed": None, "parsing_error": ModelRefusalError(raw_message=raw)}
            try:
                return {"raw": raw, "parsed": json.loads(str(raw.content)), "parsing_error": None}
            except json.JSONDecodeError as exc:
                return {"raw": raw, "parsed": None, "parsing_error": exc}

        return RunnableLambda(lambda _: None, afunc=run)


def _client(chat: _ScriptedChat, *, profile: BackendProfile | None = None) -> LangChainClient:
    return LangChainClient(
        profile=profile or BackendProfile(name="test"), factory=lambda model, max_tokens: chat, metrics=METRICS
    )


async def _call(client: LangChainClient, model: str = "claude-opus-5-5") -> Any:
    return await client.structured_call(
        system="You label events.",
        user="BTC ETF approved",
        tool_name="label",
        input_schema=SCHEMA,
        model=model,
        max_tokens=512,
    )


async def test_valid_output_is_returned_with_usage_and_cost() -> None:
    chat = _ScriptedChat(replies=[_reply('{"label": "bullish", "confidence": 0.8}')], seen=[])

    result = await _call(_client(chat))

    assert result.data == {"label": "bullish", "confidence": 0.8}
    assert result.model_id == "claude-opus-5-5"
    assert result.input_tokens == 1000 and result.output_tokens == 50
    assert result.cost_usd == pytest.approx(estimate_cost_usd("claude-opus-5-5", TokenUsage(1000, 50)))
    assert len(chat.seen) == 1


async def test_schema_violation_is_retried_with_the_error_fed_back() -> None:
    chat = _ScriptedChat(
        replies=[_reply('{"label": "bullish"}'), _reply('{"label": "bullish", "confidence": 0.6}')], seen=[]
    )

    result = await _call(_client(chat))

    assert result.data["confidence"] == 0.6
    assert len(chat.seen) == 2
    feedback = chat.seen[1][-1]
    assert isinstance(feedback, HumanMessage)
    assert "confidence" in str(feedback.content)
    # Tokens of both attempts are counted.
    assert result.output_tokens == 100


async def test_unparseable_output_twice_raises() -> None:
    chat = _ScriptedChat(replies=[_reply("not json"), _reply("still not json")], seen=[])

    with pytest.raises(StructuredOutputError, match="no valid label output"):
        await _call(_client(chat))


async def test_refusal_is_not_retried() -> None:
    chat = _ScriptedChat(replies=[_reply("", refused=True), _reply('{"label": "x", "confidence": 1}')], seen=[])

    with pytest.raises(ModelRefusedError):
        await _call(_client(chat))
    assert len(chat.seen) == 1


async def test_system_prompt_carries_cache_control_only_when_profile_asks() -> None:
    cached = _ScriptedChat(replies=[_reply('{"label": "a", "confidence": 1}')], seen=[])
    await _call(_client(cached, profile=BackendProfile(name="anthropic", cache_system_prompt=True)))
    system = cached.seen[0][0]
    assert isinstance(system, SystemMessage)
    assert system.content == [{"type": "text", "text": "You label events.", "cache_control": {"type": "ephemeral"}}]

    plain = _ScriptedChat(replies=[_reply('{"label": "a", "confidence": 1}')], seen=[])
    await _call(_client(plain))
    assert plain.seen[0][0].content == "You label events."


async def test_prompt_mode_extracts_json_from_prose() -> None:
    chat = _ScriptedChat(replies=[_reply('Sure! {"label": "neutral", "confidence": 0.5} Hope that helps.')], seen=[])
    client = _client(chat, profile=BackendProfile(name="openai", method="prompt", schema_in_prompt=True))

    result = await _call(client, model="@cf/meta/llama")

    assert result.data == {"label": "neutral", "confidence": 0.5}
    assert result.cost_usd == 0.0
    assert '"required"' in str(chat.seen[0][1].content)


async def test_metrics_count_requests_and_cache_tokens() -> None:
    model = "claude-sonnet-5-5"
    before_ok = llm_requests_total.labels(backend="test", model=model, outcome="ok")._value.get()
    before_read = llm_tokens_total.labels(backend="test", model=model, kind="cache_read")._value.get()
    chat = _ScriptedChat(replies=[_reply('{"label": "a", "confidence": 1}', cache_read=800)], seen=[])

    result = await _call(_client(chat), model=model)

    assert llm_requests_total.labels(backend="test", model=model, outcome="ok")._value.get() == before_ok + 1
    assert llm_tokens_total.labels(backend="test", model=model, kind="cache_read")._value.get() == before_read + 800
    # 1000 uncached at $2, 800 cache reads at $0.10, 50 output at $10 (per MTok).
    assert result.cost_usd == pytest.approx((1000 * 2.0 + 800 * 0.10 + 50 * 10.0) / 1_000_000)


async def test_the_chat_model_is_built_once_per_model_and_budget() -> None:
    built: list[tuple[str, int]] = []
    chat = _ScriptedChat(replies=[_reply('{"label": "a", "confidence": 1}') for _ in range(3)], seen=[])

    def factory(model: str, max_tokens: int) -> BaseChatModel:
        built.append((model, max_tokens))
        return chat

    client = LangChainClient(profile=BackendProfile(name="test"), factory=factory, metrics=METRICS)
    for _ in range(3):
        await _call(client)

    assert built == [("claude-opus-5-5", 512)]


def test_unknown_models_cost_nothing() -> None:
    assert estimate_cost_usd("qwen2.5:14b", TokenUsage(10_000, 10_000)) == 0.0
