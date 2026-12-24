"""The source and model picked for the advisor in Settings, and a client for them.

The research service keeps every AI job's pick (``GET /control/tasks/advisor``):
a built-in backend by name, or an operator-added OpenAI-compatible source with
its definition. The key never travels: an added source's key is read here,
from this process's environment, as the research service reads it from its
own. The pick is cached for a few seconds so a conversation does not pay a
request per question; when the research service cannot be reached the advisor
keeps the settings it was started with.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import cast, get_args

import httpx
from platform_llm.base import LLMClient
from platform_llm.custom_sources import CustomSource, build_source_client
from platform_llm.metrics import llm_metrics
from platform_llm.settings import CodexReasoningEffort
from platform_rag.llm import DEFAULT_OLLAMA_URL, EvalLLMSettings, eval_client
from pydantic import BaseModel, ValidationError

from platform_observability import get_logger

logger = get_logger(__name__)

TASK = "advisor"
CHOICE_TTL_S = 10.0
TIMEOUT_S = 3.0
#: The research service's own CLI budgets (``LLMResearchSettings``); an
#: advisor answer prompt is larger than an analysis, never smaller.
CLAUDE_CLI_TIMEOUT_S = 300.0
CODEX_CLI_TIMEOUT_S = 600.0
SOURCE_TIMEOUT_S = 300.0


@dataclass(frozen=True, slots=True)
class ModelChoice:
    backend: str
    model: str
    #: Set for an operator-added source; None for a built-in backend.
    source: CustomSource | None


class _JobRow(BaseModel):
    effective_backend: str
    effective_model: str
    source: CustomSource | None = None


class ResearchModelChoice:
    """Reads the advisor job's pick from llm-research-svc, cached for ``ttl_s``."""

    def __init__(
        self,
        url: str,
        *,
        ttl_s: float = CHOICE_TTL_S,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = f"{url.rstrip('/')}/control/tasks/{TASK}"
        self._ttl_s = ttl_s
        self._transport = transport
        self._clock = clock
        self._cached: tuple[float, ModelChoice | None] | None = None

    async def get(self) -> ModelChoice | None:
        now = self._clock()
        if self._cached is not None and now - self._cached[0] < self._ttl_s:
            return self._cached[1]
        choice = await self._fetch()
        self._cached = (now, choice)
        return choice

    async def _fetch(self) -> ModelChoice | None:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=self._transport) as client:
                response = await client.get(self._url)
            response.raise_for_status()
            row = _JobRow.model_validate(response.json())
        except (httpx.HTTPError, ValueError, ValidationError) as exc:
            logger.warning("advisor_model_choice_unavailable", error=type(exc).__name__)
            return None
        return ModelChoice(backend=row.effective_backend, model=row.effective_model, source=row.source)


def _env(environ: Mapping[str, str], name: str, default: str = "") -> str:
    return environ.get(f"LLM_RESEARCH_{name}") or default


def research_llm_settings(environ: Mapping[str, str] | None = None) -> EvalLLMSettings:
    """Built-in backend settings read from the research service's ``LLM_RESEARCH_*`` variables.

    Both CLIs are enabled: the research service only offers a backend it can
    build, so a pick naming one means it is installed and logged in here too.
    """
    env = os.environ if environ is None else environ
    effort = _env(env, "CODEX_REASONING_EFFORT", "low")
    codex_effort = cast("CodexReasoningEffort", effort if effort in get_args(CodexReasoningEffort) else "low")
    return EvalLLMSettings(
        ollama_base_url=_env(env, "OLLAMA_BASE_URL", env.get("OLLAMA_URL", DEFAULT_OLLAMA_URL)),
        anthropic_api_key=_env(env, "ANTHROPIC_API_KEY", env.get("ANTHROPIC_API_KEY", "")),
        openai_api_key=_env(env, "OPENAI_API_KEY", env.get("OPENAI_API_KEY", "")),
        openai_base_url=_env(env, "OPENAI_BASE_URL"),
        claude_cli_enabled=True,
        claude_cli_path=_env(env, "CLAUDE_CLI_PATH", "claude"),
        claude_cli_timeout_s=CLAUDE_CLI_TIMEOUT_S,
        codex_cli_enabled=True,
        codex_cli_path=_env(env, "CODEX_CLI_PATH", "codex"),
        codex_cli_timeout_s=CODEX_CLI_TIMEOUT_S,
        codex_reasoning_effort=codex_effort,
    )


def client_for(choice: ModelChoice, *, environ: Mapping[str, str] | None = None) -> LLMClient:
    """A client for ``choice``; raises ``ValueError`` when the backend is not configured here."""
    env = os.environ if environ is None else environ
    if choice.source is not None:
        return build_source_client(
            choice.source, timeout_s=SOURCE_TIMEOUT_S, metrics=llm_metrics("advisor_source"), environ=env
        )
    return eval_client(choice.backend, research_llm_settings(env))
