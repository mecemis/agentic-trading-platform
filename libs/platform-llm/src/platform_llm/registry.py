"""Backend registry: every LLM backend the service can reach right now.

Built once at startup from settings + environment probes (API key set? CLI
installed?). Every backend is a LangChain chat model behind
:class:`~platform_llm.langchain_client.LangChainClient`. The runtime
control and the news analysis worker
resolve (backend, model) pairs through this registry, so a dashboard switch
never selects a backend that cannot actually serve a call.

Backend names (stable, dashboard-facing):

* ``ollama``    — local Ollama server (free, default, always offered)
* ``anthropic`` — Claude with an API key
* ``openai``    — OpenAI or any OpenAI-compatible server
* ``cli``       — the Claude Code CLI on the operator's own login
* ``codex``     — the OpenAI Codex CLI on the operator's own login
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from platform_llm.base import LLMClient
from platform_llm.metrics import LLMMetrics
from platform_llm.providers import BACKENDS, build_client
from platform_llm.settings import LLMSettings
from platform_observability import get_logger

logger = get_logger(__name__)


class BackendNotAvailableError(ValueError):
    """Raised when a requested backend is not usable in this environment."""


@dataclass(frozen=True)
class BackendSpec:
    """One usable backend: its client and the models the dashboard may pick."""

    name: str
    client: LLMClient
    default_model: str
    allowed_models: tuple[str, ...]


class LLMBackendRegistry:
    """Available backends keyed by name, with (backend, model) resolution."""

    def __init__(self, *, specs: dict[str, BackendSpec], default_backend: str) -> None:
        if not specs:
            raise ValueError("registry needs at least one backend")
        if default_backend not in specs:
            default_backend = next(iter(specs))
        self._builtin = dict(specs)
        self._specs = dict(specs)
        self._default_backend = default_backend

    def replace_custom(self, custom: dict[str, BackendSpec]) -> None:
        """Swap in the operator-added sources, keeping the built-in backends.

        The merged mapping is rebuilt and swapped in one assignment, so a
        reader sees either the old set or the new one, never a mix.
        """
        clash = sorted(set(custom) & set(self._builtin))
        if clash:
            raise ValueError(f"custom sources cannot replace built-in backends: {clash}")
        self._specs = {**self._builtin, **custom}

    @property
    def default_backend(self) -> str:
        return self._default_backend

    def available(self) -> list[str]:
        return list(self._specs)

    def spec(self, name: str) -> BackendSpec:
        try:
            return self._specs[name]
        except KeyError as exc:
            raise BackendNotAvailableError(f"backend {name!r} not available; have {list(self._specs)}") from exc

    def models_by_backend(self) -> dict[str, list[str]]:
        return {name: list(spec.allowed_models) for name, spec in self._specs.items()}

    def default_models(self) -> dict[str, str]:
        return {name: spec.default_model for name, spec in self._specs.items()}

    def resolve(self, backend: str | None, model: str | None) -> tuple[LLMClient, str, str]:
        """(client, model, backend_name) for a request; validates both choices."""
        name = backend or self._default_backend
        spec = self.spec(name)
        chosen_model = model if model and model in spec.allowed_models else spec.default_model
        return spec.client, chosen_model, name


def _models(settings: LLMSettings, backend: str) -> tuple[str, tuple[str, ...]]:
    """(default model, dashboard-selectable models) for ``backend``."""
    if backend == "ollama":
        return settings.ollama_default_model, tuple(settings.allowed_model_list)
    if backend == "anthropic":
        allowed = tuple(m.strip() for m in settings.anthropic_models.split(",") if m.strip())
        return settings.anthropic_default_model, allowed
    allowed = tuple(_listed_models(settings, backend))
    return (allowed[0] if allowed else ""), allowed


def _listed_models(settings: LLMSettings, backend: str) -> Sequence[str]:
    if backend == "openai":
        return settings.openai_model_list
    if backend == "codex":
        return settings.codex_cli_model_list
    return settings.claude_cli_model_list


def build_registry(settings: LLMSettings, *, metrics: LLMMetrics) -> LLMBackendRegistry:
    """Construct every backend that is configured. Local Ollama is always offered;
    if its server is down, calls fail loudly and land as failed analyses."""
    specs: dict[str, BackendSpec] = {}
    for name in BACKENDS:
        client = build_client(settings, name, metrics=metrics)
        if client is None:
            continue
        default_model, allowed = _models(settings, name)
        specs[name] = BackendSpec(name=name, client=client, default_model=default_model, allowed_models=allowed)

    registry = LLMBackendRegistry(specs=specs, default_backend=settings.llm_backend)
    logger.info(
        "llm_backend_registry_built",
        available=registry.available(),
        default=registry.default_backend,
    )
    return registry
