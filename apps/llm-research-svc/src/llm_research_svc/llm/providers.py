"""LangChain chat-model factories, one per backend.

* ``anthropic`` — ``ChatAnthropic``. Structured output through native JSON
  schema (``output_config.format``) rather than a forced tool call, which the
  current models reject. No sampling parameters are sent. On models that
  support it, a declined request is retried server-side on a fallback model
  (``fallbacks: "default"``) before it surfaces as a refusal.
* ``ollama`` — ``ChatOllama`` against a local server; JSON schema via Ollama's
  ``format``. Free, no key; the default when no Anthropic key is set.
* ``cloudflare`` — Workers AI through its OpenAI-compatible endpoint
  (``ChatOpenAI``); the schema is spelled out in the prompt because hosted
  models differ in which response formats they accept.
"""

from __future__ import annotations

import os

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.llm.langchain_client import BackendProfile, ChatModelFactory, LangChainClient

ANTHROPIC = BackendProfile(name="anthropic", method="json_schema", cache_system_prompt=True)
OLLAMA = BackendProfile(name="ollama", method="json_schema")
CLOUDFLARE = BackendProfile(name="cloudflare", method="prompt", schema_in_prompt=True)

#: Thinking shares the output budget on current Claude models, so a small
#: ``max_tokens`` would truncate the answer. Only generated tokens are billed.
_ANTHROPIC_MIN_MAX_TOKENS = 16_000
#: Models that accept server-side refusal fallbacks.
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_CLOUDFLARE_API = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"


def has_anthropic_key(settings: LLMResearchSettings) -> bool:
    return bool(settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"))


def has_cloudflare_credentials(settings: LLMResearchSettings) -> bool:
    return bool(settings.cloudflare_account_id and settings.cloudflare_api_token)


def anthropic_factory(settings: LLMResearchSettings) -> ChatModelFactory:
    api_key = settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")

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


def ollama_factory(settings: LLMResearchSettings) -> ChatModelFactory:
    def build(model: str, max_tokens: int) -> BaseChatModel:
        return ChatOllama(
            model=model,
            base_url=settings.ollama_base_url,
            num_predict=max_tokens,
            temperature=0,
            client_kwargs={"timeout": float(settings.llm_timeout_s)},
        )

    return build


def cloudflare_factory(settings: LLMResearchSettings) -> ChatModelFactory:
    base_url = _CLOUDFLARE_API.format(account_id=settings.cloudflare_account_id)

    def build(model: str, max_tokens: int) -> BaseChatModel:
        return ChatOpenAI(
            model=model,
            base_url=base_url,
            api_key=SecretStr(settings.cloudflare_api_token),
            max_completion_tokens=max_tokens,
            timeout=float(settings.llm_timeout_s),
            max_retries=2,
        )

    return build


def build_client(settings: LLMResearchSettings, backend: str) -> LangChainClient | None:
    """A client for ``backend``, or None when its credentials are missing."""
    if backend == "anthropic":
        if not has_anthropic_key(settings):
            return None
        return LangChainClient(profile=ANTHROPIC, factory=anthropic_factory(settings))
    if backend == "cloudflare":
        if not has_cloudflare_credentials(settings):
            return None
        return LangChainClient(profile=CLOUDFLARE, factory=cloudflare_factory(settings))
    if backend == "ollama":
        return LangChainClient(profile=OLLAMA, factory=ollama_factory(settings))
    raise ValueError(f"unknown LLM backend {backend!r}")


def resolve_backend(settings: LLMResearchSettings) -> str:
    """The configured backend; ``auto`` means Claude when a key is set, else local Ollama."""
    if settings.llm_backend != "auto":
        return settings.llm_backend
    return "anthropic" if has_anthropic_key(settings) else "ollama"
