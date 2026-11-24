"""Provider factories: the request each backend would send (no network)."""

from __future__ import annotations

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.llm.langchain_client import with_title
from llm_research_svc.llm.providers import anthropic_factory, build_client

pytestmark = pytest.mark.unit

SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string"}},
    "required": ["label"],
    "additionalProperties": False,
}


def _anthropic_payload(model: str) -> dict:
    chat = anthropic_factory(LLMResearchSettings(anthropic_api_key="test-key"))(model, 1024)
    assert isinstance(chat, ChatAnthropic)
    bound = chat.with_structured_output(with_title(SCHEMA, "label"), method="json_schema")
    # The structured runnable is ``bound_model | parser``; read the bound kwargs.
    kwargs = bound.first.kwargs  # type: ignore[attr-defined]
    system = SystemMessage(content=[{"type": "text", "text": "instructions", "cache_control": {"type": "ephemeral"}}])
    return chat._get_request_payload([system, HumanMessage("hi")], **kwargs)


def test_claude_requests_use_native_json_schema_and_no_forced_tool() -> None:
    payload = _anthropic_payload("claude-opus-5-5")

    assert payload["model"] == "claude-opus-5-5"
    assert payload["output_config"]["format"]["type"] == "json_schema"
    assert "tool_choice" not in payload and "tools" not in payload
    for sampling in ("temperature", "top_p", "top_k"):
        assert sampling not in payload


def test_claude_output_budget_leaves_room_for_thinking() -> None:
    assert _anthropic_payload("claude-opus-5-5")["max_tokens"] >= 16_000


def test_system_prompt_is_cacheable() -> None:
    system = _anthropic_payload("claude-opus-5-5")["system"]
    assert system[-1]["cache_control"] == {"type": "ephemeral"}


def test_refusal_fallback_only_where_the_model_supports_it() -> None:
    opus = _anthropic_payload("claude-opus-5-5")
    assert opus["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in opus["betas"]

    haiku = _anthropic_payload("claude-haiku-5-5")
    assert "fallbacks" not in haiku


def test_backends_without_credentials_are_not_built(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings = LLMResearchSettings(anthropic_api_key="", cloudflare_account_id="", cloudflare_api_token="")

    assert build_client(settings, "anthropic") is None
    assert build_client(settings, "cloudflare") is None
    assert build_client(settings, "ollama") is not None


def test_unknown_backend_is_an_error() -> None:
    with pytest.raises(ValueError, match="unknown LLM backend"):
        build_client(LLMResearchSettings(), "cli")


def test_auto_backend_prefers_claude_when_a_key_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert LLMResearchSettings().llm_backend == "ollama"
    assert LLMResearchSettings(anthropic_api_key="k").llm_backend == "anthropic"
    assert LLMResearchSettings(llm_backend="ollama", anthropic_api_key="k").llm_backend == "ollama"


def test_schema_without_title_gets_the_tool_name() -> None:
    assert with_title(SCHEMA, "label")["title"] == "label"
    assert with_title({**SCHEMA, "title": "kept"}, "label")["title"] == "kept"
