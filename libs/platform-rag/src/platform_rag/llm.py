"""An LLM client for offline eval tools (drafting, judging), outside any service.

Services pass their own pydantic settings to ``platform_llm``; the eval CLIs
have none, so this module supplies the few values they need from the
environment, with local defaults. Ollama needs nothing; ``cli`` uses the
Claude Code login; ``anthropic`` needs ``ANTHROPIC_API_KEY``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field

from platform_llm.base import LLMClient
from platform_llm.metrics import llm_metrics
from platform_llm.providers import build_client
from platform_llm.settings import AnthropicEffort, CodexReasoningEffort, OpenAIStructuredOutput

DEFAULT_OLLAMA_URL = "http://localhost:11434"
EVAL_TIMEOUT_S = 300.0


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class EvalLLMSettings:
    llm_backend: str = "ollama"
    llm_timeout_s: float = EVAL_TIMEOUT_S
    ollama_base_url: str = field(default_factory=lambda: _env("OLLAMA_URL", DEFAULT_OLLAMA_URL))
    ollama_default_model: str = "qwen2.5:14b"
    allowed_model_list: Sequence[str] = ()
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    anthropic_models: str = ""
    anthropic_default_model: str = "claude-sonnet-5-5"
    anthropic_effort: AnthropicEffort | None = None
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_base_url: str = ""
    openai_model_list: Sequence[str] = ()
    openai_structured_output: OpenAIStructuredOutput = "json_schema"
    claude_cli_enabled: bool = True
    claude_cli_path: str = "claude"
    claude_cli_timeout_s: float = EVAL_TIMEOUT_S
    claude_cli_model_list: Sequence[str] = ()
    codex_cli_enabled: bool = False
    codex_cli_path: str = "codex"
    codex_cli_timeout_s: float = EVAL_TIMEOUT_S
    codex_cli_model_list: Sequence[str] = ()
    codex_reasoning_effort: CodexReasoningEffort = "low"


def eval_client(backend: str, settings: EvalLLMSettings | None = None) -> LLMClient:
    client = build_client(settings or EvalLLMSettings(), backend, metrics=llm_metrics("rag_eval"))
    if client is None:
        raise ValueError(f"LLM backend {backend!r} is not configured here")
    return client
