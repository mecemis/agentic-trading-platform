"""LangChain chat-model factories, one per backend.

* ``ollama`` — ``ChatOllama`` against a local server; JSON schema via Ollama's
  ``format``. Free, no key, always available, and the default.
* ``anthropic`` — ``ChatAnthropic`` with an API key. Structured output through
  native JSON schema (``output_config.format``) rather than a forced tool call,
  which the current models reject. No sampling parameters are sent. On models
  that support it, a declined request is retried server-side on a fallback
  model (``fallbacks: "default"``) before it surfaces as a refusal.
* ``openai`` — ``ChatOpenAI`` with an API key. With a base URL it reaches any
  OpenAI-compatible server instead (OpenRouter, Groq, vLLM, LM Studio...).
  Endpoints that do not accept a JSON-schema response format can switch to
  ``prompt``, where the schema goes in the prompt.
* ``cli`` — the Claude Code CLI on the operator's own login, no API key
  (see :mod:`platform_llm.claude_cli`).
* ``codex`` — the OpenAI Codex CLI on the operator's own login, no API key;
  the schema is enforced by the CLI's ``--output-schema``
  (see :mod:`platform_llm.codex_cli`).

Every backend except ``ollama`` is opt-in: it is offered only once its key,
URL or switch is set.
"""

from __future__ import annotations

import os
import shutil

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from platform_llm.claude_cli import ChatClaudeCli
from platform_llm.codex_cli import ChatCodexCli
from platform_llm.langchain_client import BackendProfile, ChatModelFactory, LangChainClient
from platform_llm.metrics import LLMMetrics
from platform_llm.settings import LLMSettings

ANTHROPIC = BackendProfile(name="anthropic", method="json_schema", cache_system_prompt=True)
OLLAMA = BackendProfile(name="ollama", method="json_schema")
OPENAI = BackendProfile(name="openai", method="json_schema")
OPENAI_PROMPT = BackendProfile(name="openai", method="prompt", schema_in_prompt=True)
CLAUDE_CLI = BackendProfile(name="cli", method="prompt", schema_in_prompt=True)
CODEX_CLI = BackendProfile(name="codex", method="prompt", schema_in_prompt=True, schema_kwarg=True)

BACKENDS = ("ollama", "anthropic", "openai", "cli", "codex")

#: Thinking shares the output budget on current Claude models, so a small
#: ``max_tokens`` would truncate the answer. Only generated tokens are billed.
_ANTHROPIC_MIN_MAX_TOKENS = 16_000
#: Models that accept server-side refusal fallbacks.
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
#: Local OpenAI-compatible servers take no key, but the client requires one.
_NO_KEY = "unused"


def anthropic_api_key(settings: LLMSettings) -> str:
    return settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")


def openai_api_key(settings: LLMSettings) -> str:
    return settings.openai_api_key or os.environ.get("OPENAI_API_KEY", "")


def is_configured(settings: LLMSettings, backend: str) -> bool:
    """Whether ``backend`` has what it needs to make a call."""
    if backend == "ollama":
        return True
    if backend == "anthropic":
        return bool(anthropic_api_key(settings))
    if backend == "openai":
        return bool(openai_api_key(settings) or settings.openai_base_url) and bool(settings.openai_model_list)
    if backend == "cli":
        return settings.claude_cli_enabled and shutil.which(settings.claude_cli_path) is not None
    if backend == "codex":
        return settings.codex_cli_enabled and shutil.which(settings.codex_cli_path) is not None
    raise ValueError(f"unknown LLM backend {backend!r}")


def ollama_factory(settings: LLMSettings) -> ChatModelFactory:
    def build(model: str, max_tokens: int) -> BaseChatModel:
        return ChatOllama(
            model=model,
            base_url=settings.ollama_base_url,
            num_predict=max_tokens,
            temperature=0,
            client_kwargs={"timeout": float(settings.llm_timeout_s)},
        )

    return build


def anthropic_factory(settings: LLMSettings) -> ChatModelFactory:
    api_key = anthropic_api_key(settings)

    def build(model: str, max_tokens: int) -> BaseChatModel:
        fallback = model.startswith(_FALLBACK_MODELS)
        return ChatAnthropic(
            model_name=model,
            max_tokens_to_sample=max(max_tokens, _ANTHROPIC_MIN_MAX_TOKENS),
            api_key=SecretStr(api_key),
            timeout=float(settings.llm_timeout_s),
            max_retries=2,
            effort=settings.anthropic_effort,
            betas=[_FALLBACK_BETA] if fallback else None,
            model_kwargs={"fallbacks": "default"} if fallback else {},
            stop=None,
        )

    return build


def openai_factory(settings: LLMSettings) -> ChatModelFactory:
    api_key = openai_api_key(settings) or _NO_KEY

    def build(model: str, max_tokens: int) -> BaseChatModel:
        return ChatOpenAI(
            model=model,
            base_url=settings.openai_base_url or None,
            api_key=SecretStr(api_key),
            max_completion_tokens=max_tokens,
            timeout=float(settings.llm_timeout_s),
            max_retries=2,
        )

    return build


def claude_cli_factory(settings: LLMSettings) -> ChatModelFactory:
    def build(model: str, max_tokens: int) -> BaseChatModel:
        # The CLI has no output-token flag; the model's own limit applies.
        return ChatClaudeCli(
            model=model, cli_path=settings.claude_cli_path, timeout_s=float(settings.claude_cli_timeout_s)
        )

    return build


def codex_cli_factory(settings: LLMSettings) -> ChatModelFactory:
    def build(model: str, max_tokens: int) -> BaseChatModel:
        # No output-token flag here either; the schema keeps answers short.
        return ChatCodexCli(
            model=model,
            cli_path=settings.codex_cli_path,
            timeout_s=float(settings.codex_cli_timeout_s),
            reasoning_effort=settings.codex_reasoning_effort,
        )

    return build


def build_client(settings: LLMSettings, backend: str, *, metrics: LLMMetrics) -> LangChainClient | None:
    """A client for ``backend``, or None when it is not configured."""
    if not is_configured(settings, backend):
        return None
    if backend == "ollama":
        return LangChainClient(profile=OLLAMA, factory=ollama_factory(settings), metrics=metrics)
    if backend == "anthropic":
        return LangChainClient(profile=ANTHROPIC, factory=anthropic_factory(settings), metrics=metrics)
    if backend == "openai":
        profile = OPENAI if settings.openai_structured_output == "json_schema" else OPENAI_PROMPT
        return LangChainClient(profile=profile, factory=openai_factory(settings), metrics=metrics)
    if backend == "cli":
        return LangChainClient(profile=CLAUDE_CLI, factory=claude_cli_factory(settings), metrics=metrics)
    return LangChainClient(profile=CODEX_CLI, factory=codex_cli_factory(settings), metrics=metrics)
