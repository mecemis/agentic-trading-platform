"""Backend registry: every LLM backend the service can reach right now.

Built once at startup from settings + environment probes (API keys present?
credentials configured?). Every backend is a LangChain chat model behind
:class:`~llm_research_svc.llm.langchain_client.LangChainClient`. The runtime
control and the news analysis worker
resolve (backend, model) pairs through this registry, so a dashboard switch
never selects a backend that cannot actually serve a call.

Backend names (stable, dashboard-facing):

* ``ollama``     — local Ollama server (free, default)
* ``anthropic``  — Claude (cloud, needs ANTHROPIC_API_KEY)
* ``cloudflare`` — Cloudflare Workers AI (needs account id + API token)
"""

from __future__ import annotations

from dataclasses import dataclass

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.providers import build_client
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
        self._specs = dict(specs)
        self._default_backend = default_backend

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


def _parse_models(raw: str) -> tuple[str, ...]:
    return tuple(m.strip() for m in raw.split(",") if m.strip())


def build_registry(settings: LLMResearchSettings) -> LLMBackendRegistry:
    """Construct every backend whose credentials are present."""
    specs: dict[str, BackendSpec] = {}

    # Local Ollama is always offered; if the server is down, calls fail loudly
    # and land as failed analyses.
    ollama = build_client(settings, "ollama")
    if ollama is not None:
        specs["ollama"] = BackendSpec(
            name="ollama",
            client=ollama,
            default_model=settings.news_analysis_model or settings.ollama_model,
            allowed_models=_parse_models(settings.allowed_models),
        )

    anthropic = build_client(settings, "anthropic")
    if anthropic is not None:
        specs["anthropic"] = BackendSpec(
            name="anthropic",
            client=anthropic,
            default_model=settings.anthropic_default_model,
            allowed_models=_parse_models(settings.anthropic_models),
        )

    cloudflare = build_client(settings, "cloudflare")
    if cloudflare is not None:
        cf_models = _parse_models(settings.cloudflare_models)
        specs["cloudflare"] = BackendSpec(
            name="cloudflare",
            client=cloudflare,
            default_model=cf_models[0] if cf_models else "",
            allowed_models=cf_models,
        )

    registry = LLMBackendRegistry(specs=specs, default_backend=settings.llm_backend)
    logger.info(
        "llm_backend_registry_built",
        available=registry.available(),
        default=registry.default_backend,
    )
    return registry
