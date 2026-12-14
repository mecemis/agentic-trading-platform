"""Provider factories: the request each backend would send (no network)."""

from __future__ import annotations

import shutil
from functools import partial

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.observability import LLM_METRICS
from platform_llm.langchain_client import with_title
from platform_llm.providers import BACKENDS, anthropic_factory, openai_factory
from platform_llm.providers import build_client as _build_client
from platform_llm.registry import build_registry
from platform_llm.settings import LLMSettings

pytestmark = pytest.mark.unit

build_client = partial(_build_client, metrics=LLM_METRICS)


def test_service_settings_satisfy_the_library_protocol() -> None:
    settings: LLMSettings = LLMResearchSettings()  # mypy checks the structural match

    assert settings.llm_backend == "ollama"


def test_ollama_default_model_follows_the_news_analysis_model() -> None:
    # The registry's Ollama default is the news-analysis model when one is set.
    assert LLMResearchSettings(ollama_model="base").ollama_default_model == "base"
    chosen = LLMResearchSettings(ollama_model="base", news_analysis_model="news")
    assert chosen.ollama_default_model == "news"
    _, model, _ = build_registry(chosen, metrics=LLM_METRICS).resolve("ollama", None)
    assert model == "news"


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


@pytest.fixture
def no_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.mark.usefixtures("no_env_keys")
def test_only_ollama_is_offered_out_of_the_box() -> None:
    settings = LLMResearchSettings()

    assert settings.llm_backend == "ollama"
    assert [b for b in BACKENDS if build_client(settings, b) is not None] == ["ollama"]


@pytest.mark.usefixtures("no_env_keys")
def test_an_api_key_adds_a_backend_without_changing_the_default() -> None:
    settings = LLMResearchSettings(anthropic_api_key="k")

    assert settings.llm_backend == "ollama"
    assert build_client(settings, "anthropic") is not None


@pytest.mark.usefixtures("no_env_keys")
def test_openai_needs_a_key_or_url_and_a_model() -> None:
    assert build_client(LLMResearchSettings(openai_api_key="k"), "openai") is None
    assert build_client(LLMResearchSettings(openai_models="gpt-test"), "openai") is None
    assert build_client(LLMResearchSettings(openai_api_key="k", openai_models="gpt-test"), "openai") is not None
    keyless_local = LLMResearchSettings(openai_base_url="http://localhost:1234/v1", openai_models="local")
    assert build_client(keyless_local, "openai") is not None


def test_openai_compatible_endpoint_and_structured_output_mode() -> None:
    settings = LLMResearchSettings(
        openai_api_key="k",
        openai_base_url="https://llm.example/v1",
        openai_models="m",
        openai_structured_output="prompt",
    )
    chat = openai_factory(settings)("m", 512)
    client = build_client(settings, "openai")

    assert isinstance(chat, ChatOpenAI)
    assert chat.openai_api_base == "https://llm.example/v1"
    assert chat.max_tokens == 512
    default = build_client(LLMResearchSettings(openai_api_key="k", openai_models="m"), "openai")
    assert client is not None and client.backend == "openai"
    assert default is not None
    assert (client._profile.method, default._profile.method) == ("prompt", "json_schema")  # noqa: SLF001


def test_claude_cli_is_opt_in_and_needs_the_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda path: "/usr/local/bin/claude" if path == "claude" else None)

    assert build_client(LLMResearchSettings(), "cli") is None
    assert build_client(LLMResearchSettings(claude_cli_enabled=True), "cli") is not None
    missing = LLMResearchSettings(claude_cli_enabled=True, claude_cli_path="/nope/claude")
    assert build_client(missing, "cli") is None


def test_codex_cli_is_opt_in_and_needs_the_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda path: "/usr/local/bin/codex" if path == "codex" else None)

    assert build_client(LLMResearchSettings(), "codex") is None
    client = build_client(LLMResearchSettings(codex_cli_enabled=True), "codex")
    assert client is not None and client.backend == "codex"
    missing = LLMResearchSettings(codex_cli_enabled=True, codex_cli_path="/nope/codex")
    assert build_client(missing, "codex") is None


def test_unknown_backend_is_an_error() -> None:
    with pytest.raises(ValueError, match="unknown LLM backend"):
        build_client(LLMResearchSettings(), "no-such-backend")


def test_schema_without_title_gets_the_tool_name() -> None:
    assert with_title(SCHEMA, "label")["title"] == "label"
    assert with_title({**SCHEMA, "title": "kept"}, "label")["title"] == "kept"
