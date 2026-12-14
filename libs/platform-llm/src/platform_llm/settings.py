"""What the LLM layer needs to know about a service's configuration.

A read-only protocol rather than a settings class: each service keeps its own
pydantic settings (env prefix, defaults, extra fields) and passes them in; any
object exposing these attributes works. Properties, so plain fields and
computed properties (``allowed_model_list`` parsed from a CSV) both satisfy it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Protocol

AnthropicEffort = Literal["low", "medium", "high", "xhigh", "max"]
CodexReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh"]
OpenAIStructuredOutput = Literal["json_schema", "prompt"]


class LLMSettings(Protocol):
    """Backend configuration read by :mod:`platform_llm.providers` and :mod:`platform_llm.registry`."""

    @property
    def llm_backend(self) -> str: ...
    @property
    def llm_timeout_s(self) -> float: ...

    # Ollama (always offered)
    @property
    def ollama_base_url(self) -> str: ...
    @property
    def ollama_default_model(self) -> str: ...
    @property
    def allowed_model_list(self) -> Sequence[str]: ...

    # Anthropic API
    @property
    def anthropic_api_key(self) -> str: ...
    @property
    def anthropic_models(self) -> str: ...
    @property
    def anthropic_default_model(self) -> str: ...
    @property
    def anthropic_effort(self) -> AnthropicEffort | None: ...

    # OpenAI or an OpenAI-compatible server
    @property
    def openai_api_key(self) -> str: ...
    @property
    def openai_base_url(self) -> str: ...
    @property
    def openai_model_list(self) -> Sequence[str]: ...
    @property
    def openai_structured_output(self) -> OpenAIStructuredOutput: ...

    # Claude Code CLI
    @property
    def claude_cli_enabled(self) -> bool: ...
    @property
    def claude_cli_path(self) -> str: ...
    @property
    def claude_cli_timeout_s(self) -> float: ...
    @property
    def claude_cli_model_list(self) -> Sequence[str]: ...

    # OpenAI Codex CLI
    @property
    def codex_cli_enabled(self) -> bool: ...
    @property
    def codex_cli_path(self) -> str: ...
    @property
    def codex_cli_timeout_s(self) -> float: ...
    @property
    def codex_cli_model_list(self) -> Sequence[str]: ...
    @property
    def codex_reasoning_effort(self) -> CodexReasoningEffort: ...
