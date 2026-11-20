"""Composition root: build the runner + outcome worker from settings.

Kept separate from ``main.py`` so the wiring is importable/testable and the
lifespan stays thin. Returns ``None`` when the service can't classify (no LLM
key) so the service still boots and idles safely.
"""

from __future__ import annotations

import os

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.classifier import EventClassifier
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.gateway import InMemoryRateLimiter, ResearchGateway
from llm_research_svc.ingest.cryptopanic import CryptoPanicAdapter
from llm_research_svc.ingest.narrative_reader import NarrativeObservationReader
from llm_research_svc.ingest.news_rss import NewsRssAdapter
from llm_research_svc.ingest.normalizer import IngestAdapter
from llm_research_svc.llm.anthropic_client import AnthropicClient
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.cache import InMemoryCache
from llm_research_svc.llm.cli_client import ClaudeCliClient
from llm_research_svc.llm.cloudflare_client import CloudflareWorkersAiClient
from llm_research_svc.llm.codex_cli_client import CodexCliClient
from llm_research_svc.llm.ollama_client import OllamaClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.outcome_worker import OutcomeWorker, make_candle_price_fetcher
from llm_research_svc.publisher import ShadowPublisher
from llm_research_svc.runner import ResearchRunner
from llm_research_svc.store.postgres import PostgresResearchStore
from platform_config.nats_client import NatsBus
from platform_observability import get_logger

logger = get_logger(__name__)


def _has_api_key(settings: LLMResearchSettings) -> bool:
    return bool(settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"))


def _build_llm(settings: LLMResearchSettings, *, backend: str | None = None) -> LLMClient | None:
    """Pick the LLM backend (env default, or an explicit runtime override)."""
    chosen = backend or settings.llm_backend
    if chosen == "anthropic":
        if not _has_api_key(settings):
            logger.warning(
                "llm_research_disabled_no_api_key",
                note="llm_backend=anthropic but no key; set ANTHROPIC_API_KEY or use llm_backend=ollama",
            )
            return None
        return AnthropicClient(api_key=settings.anthropic_api_key)
    if chosen == "cli":
        return ClaudeCliClient(cli_path=settings.claude_cli_path, timeout_s=settings.llm_timeout_s)
    if chosen == "codex":
        return CodexCliClient(cli_path=settings.codex_cli_path, timeout_s=settings.codex_timeout_s)
    if chosen == "cloudflare":
        if not (settings.cloudflare_account_id and settings.cloudflare_api_token):
            logger.warning("llm_research_cloudflare_missing_credentials")
            return None
        return CloudflareWorkersAiClient(
            account_id=settings.cloudflare_account_id,
            api_token=settings.cloudflare_api_token,
            timeout_s=settings.llm_timeout_s,
        )
    # Default: local Ollama model — free, no API key.
    return OllamaClient(base_url=settings.ollama_base_url, timeout_s=settings.llm_timeout_s)


def _models_for(settings: LLMResearchSettings) -> tuple[str, str]:
    """(classify_model, critique_model) for the active backend.

    The local Ollama model serves both passes (free); the Anthropic/CLI backends
    keep the Haiku-classify / Opus-critique split.
    """
    if settings.llm_backend == "ollama":
        return settings.ollama_model, settings.ollama_model
    return settings.classify_model, settings.critique_model


def build_classifier(
    settings: LLMResearchSettings, *, model: str | None = None, backend: str | None = None
) -> EventClassifier | None:
    """Build the classifier, optionally overriding model/backend (live switches).

    Returns None when classification is unavailable (anthropic backend, no key).
    An overriding ``model`` is used for both the classify and self-critique passes.
    """
    llm = _build_llm(settings, backend=backend)
    if llm is None:
        return None
    if model is not None:
        classify_model = critique_model = model
    else:
        classify_model, critique_model = _models_for(settings)
    return EventClassifier(
        llm=llm,
        # In-memory cache: single-process shadow service. The DB UNIQUE(dedup_key)
        # is the authoritative idempotency guard; RedisCache is available for
        # cross-restart reproducibility when we scale out.
        cache=InMemoryCache(),
        classify_model=classify_model,
        critique_model=critique_model,
        prompt_version=settings.prompt_version,
        max_tokens=settings.llm_max_output_tokens,
    )


def build_control(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
) -> ResearchControl:
    """Build the DB-backed runtime control (on/off + backend + model).

    With a registry the control validates backend/model pairs against what is
    actually reachable; without one (legacy callers, tests) it falls back to
    the env-configured backend + single allow-list.
    """
    initial_model, _ = _models_for(settings)
    if registry is None:
        return ResearchControl(
            session_factory=session_factory,
            default_enabled=settings.enabled,
            default_model=initial_model,
            allowed_models=settings.allowed_model_list,
            default_backend=settings.llm_backend,
        )
    default_backend = registry.default_backend
    return ResearchControl(
        session_factory=session_factory,
        default_enabled=settings.enabled,
        default_model=registry.default_models().get(default_backend, initial_model),
        allowed_models=registry.models_by_backend().get(default_backend, settings.allowed_model_list),
        default_backend=default_backend,
        models_by_backend=registry.models_by_backend(),
        default_models=registry.default_models(),
    )


def build_runner(
    settings: LLMResearchSettings,
    *,
    nats: NatsBus,
    session_factory: async_sessionmaker[AsyncSession],
) -> ResearchRunner | None:
    """Assemble the full pipeline, or None if classification is unavailable."""
    classifier = build_classifier(settings)
    if classifier is None:
        return None
    gateway = ResearchGateway(
        confidence_min=settings.confidence_min,
        staleness_ttl_s=settings.staleness_ttl_s,
        rate_limiter=InMemoryRateLimiter(
            window_s=settings.rate_limit_window_s,
            max_events=settings.rate_limit_max,
        ),
    )
    publisher = ShadowPublisher(nats=nats, shadow_only=settings.shadow_only)
    store = PostgresResearchStore(session_factory=session_factory)

    universe = settings.symbol_list
    adapters: list[IngestAdapter] = [
        NarrativeObservationReader(session_factory=session_factory),
        NewsRssAdapter(rss_urls=settings.news_rss_url_list, universe=universe),
        CryptoPanicAdapter(api_key=settings.cryptopanic_api_key, universe=universe),
    ]
    return ResearchRunner(
        adapters=adapters,
        classifier=classifier,
        gateway=gateway,
        publisher=publisher,
        store=store,
        environment="shadow" if settings.shadow_only else settings.trading_env,
        max_candidates_per_cycle=settings.max_candidates_per_cycle,
    )


def build_outcome_worker(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
) -> OutcomeWorker:
    """Build the calibration worker (Postgres candle price fetcher)."""
    store = PostgresResearchStore(session_factory=session_factory)
    return OutcomeWorker(
        store=store,
        price_fetcher=make_candle_price_fetcher(session_factory=session_factory),
        horizon_hours=settings.outcome_horizon_hours,
        adverse_threshold_pct=settings.adverse_move_threshold_pct,
    )
