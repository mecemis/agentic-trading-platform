"""llm-research-svc entry point.

Advisory LLM event-risk research layer. Boots via the standard
``service_lifespan`` (NATS + DB), ensures the RESEARCH JetStream stream exists,
and runs a periodic ingest→classify→gateway→publish cycle gated by runtime
control (on/off + model switch, dashboard-driven, DB-persisted). Shadow-only in
v1: it never touches the capital path.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from llm_research_svc.bot_plan import init_bot_plan_api
from llm_research_svc.bot_plan import router as bot_plan_router
from llm_research_svc.bot_plan.wiring import build_bot_plan
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import (
    BackendNotAllowedError,
    ControlState,
    ModelNotAllowedError,
    ResearchControl,
)
from llm_research_svc.earnings_analysis import earnings_analysis_router, init_earnings_analysis_api
from llm_research_svc.earnings_analysis.wiring import build_earnings_analysis
from llm_research_svc.equity_sector_analysis import equity_sector_analysis_router, init_equity_sector_analysis_api
from llm_research_svc.equity_sector_analysis.wiring import build_equity_sector_analysis
from llm_research_svc.fund_analysis import fund_analysis_router, init_fund_analysis_api
from llm_research_svc.fund_analysis.wiring import build_fund_analysis
from llm_research_svc.llm.registry import LLMBackendRegistry, build_registry
from llm_research_svc.market_analysis import init_market_analysis_api
from llm_research_svc.market_analysis import router as market_analysis_router
from llm_research_svc.market_analysis.wiring import build_market_analysis
from llm_research_svc.narrative_analysis import init_narrative_analysis_api
from llm_research_svc.narrative_analysis import router as narrative_analysis_router
from llm_research_svc.narrative_analysis.wiring import build_narrative_analysis
from llm_research_svc.news.analysis import NewsAnalysisWorker
from llm_research_svc.news.api import init_news_api
from llm_research_svc.news.api import router as news_router
from llm_research_svc.news.calibration import NewsCalibrationWorker
from llm_research_svc.news.wiring import NewsComponents, build_news
from llm_research_svc.news.worker import NewsIngestWorker
from llm_research_svc.outcome_worker import OutcomeWorker
from llm_research_svc.runner import ResearchRunner
from llm_research_svc.squeeze_analysis.api import init_squeeze_analysis_api
from llm_research_svc.squeeze_analysis.api import router as squeeze_analysis_router
from llm_research_svc.squeeze_analysis.wiring import build_squeeze_analysis
from llm_research_svc.value_analysis import init_value_analysis_api, value_analysis_router
from llm_research_svc.value_analysis.wiring import build_value_analysis
from llm_research_svc.wiring import build_classifier, build_control, build_outcome_worker, build_runner
from platform_config import get_clock, get_nats
from platform_config.service import service_lifespan
from platform_events.streams import Streams
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)

_VERSION = "0.1.0"

# The outcome/calibration worker runs far less often than the ingest cycle —
# signals only mature after their horizon (hours), so hourly is plenty.
_OUTCOME_INTERVAL_S = 3600
# How often the cycle loop re-reads control (so on/off + model switches take
# effect within seconds, not a full cycle interval).
_CONTROL_POLL_S = 15

# Liveness marker + the runtime control singleton (set during lifespan) so the
# /status and /control endpoints can read/mutate it.
_ready: bool = False
_control: ResearchControl | None = None
_registry: LLMBackendRegistry | None = None


async def ensure_research_stream() -> None:
    """Create/update the RESEARCH JetStream stream (idempotent, fail-soft)."""
    try:
        cfg = Streams.RESEARCH
        await get_nats().ensure_stream(name=cfg.name, subjects=cfg.subjects, max_age=cfg.max_age_hours * 3600)
        logger.info("research_stream_ensured", name=cfg.name, subjects=cfg.subjects)
    except Exception as exc:  # noqa: BLE001 — never block startup on stream setup
        logger.warning("research_stream_ensure_failed", error=str(exc), error_type=type(exc).__name__)


async def _cycle_loop(runner: ResearchRunner, control: ResearchControl, settings: LLMResearchSettings) -> None:
    """Run cycles when enabled + due, polling control frequently.

    Gates on ``control.enabled`` (pause = skip cycles, zero LLM calls) and swaps
    the classifier when the controlled model changes — both take effect within
    ``_CONTROL_POLL_S`` rather than a full cycle interval.
    """
    loop = asyncio.get_running_loop()
    next_due = loop.time()
    active_backend = settings.llm_backend
    while True:
        try:
            state = await control.get_state()
            if state.enabled and loop.time() >= next_due:
                if state.model != runner.classify_model or state.backend != active_backend:
                    new_clf = build_classifier(settings, model=state.model, backend=state.backend)
                    if new_clf is not None:
                        runner.set_classifier(new_clf)
                        active_backend = state.backend
                        logger.info("research_model_switched", model=state.model, backend=state.backend)
                await runner.run_cycle()
                next_due = loop.time() + settings.cycle_interval_s
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a cycle error must not kill the loop
            logger.exception("research_cycle_loop_error")
        await asyncio.sleep(min(_CONTROL_POLL_S, settings.cycle_interval_s))


async def _outcome_loop(worker: OutcomeWorker, interval_s: int) -> None:
    """Label matured signals for calibration forever, fail-soft."""
    while True:
        try:
            await worker.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("outcome_loop_error")
        await asyncio.sleep(interval_s)


async def _news_ingest_loop(worker: NewsIngestWorker, interval_s: int) -> None:
    """Poll the news index sources forever, fail-soft."""
    while True:
        try:
            await worker.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a cycle error must not kill the loop
            logger.exception("news_ingest_loop_error")
        await asyncio.sleep(interval_s)


async def _news_analysis_loop(worker: NewsAnalysisWorker, poll_s: int) -> None:
    """Drain operator-requested analyses; idle-poll the queue otherwise."""
    while True:
        try:
            processed = await worker.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — e.g. transient DB error on claim
            logger.exception("news_analysis_loop_error")
            processed = False
        if not processed:
            await asyncio.sleep(poll_s)


async def _news_calibration_loop(worker: NewsCalibrationWorker, interval_s: int) -> None:
    """Score matured analysis impacts against realized returns, fail-soft."""
    while True:
        try:
            await worker.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("news_calibration_loop_error")
        await asyncio.sleep(interval_s)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup + shutdown: infra, control, background loops. Own DB engine."""
    global _ready, _control, _registry  # noqa: PLW0603 — liveness + control/registry singletons

    settings = LLMResearchSettings()
    # Prefer the platform-common infra vars (DATABASE_URL / NATS_URL) when set,
    # matching the CLAUDE.md convention; fall back to the prefixed settings.
    settings.nats_url = os.environ.get("NATS_URL", settings.nats_url)
    settings.database_url = os.environ.get("DATABASE_URL", settings.database_url)

    async with service_lifespan(
        app,
        service_name="llm-research-svc",
        settings=settings,
        setup_db=False,
        setup_nats=True,
    ):
        await ensure_research_stream()

        engine = create_async_engine(settings.database_url, pool_size=5, max_overflow=5)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        registry = build_registry(settings)
        _registry = registry
        control = build_control(settings, session_factory=session_factory, registry=registry)
        try:
            await control.load()
        except Exception as exc:  # noqa: BLE001 — fall back to env defaults if DB unavailable
            logger.warning("research_control_load_failed", error=str(exc), error_type=type(exc).__name__)
        _control = control

        # Narrative Intel → Opportunities AI analysis (operator tooling; reads the
        # materialized narrative snapshots, DB + HTTP only, no NATS, no persistence).
        init_narrative_analysis_api(
            build_narrative_analysis(settings, session_factory=session_factory, registry=registry, control=control)
        )

        # Markets → per-pair chart AI analysis (operator tooling; candles from the
        # DB, levels from market-data-svc over HTTP, news from the news store —
        # DB + HTTP only, no NATS, no persistence).
        init_market_analysis_api(
            build_market_analysis(settings, session_factory=session_factory, registry=registry, control=control)
        )
        init_earnings_analysis_api(
            build_earnings_analysis(settings, session_factory=session_factory, registry=registry, control=control)
        )
        init_equity_sector_analysis_api(
            build_equity_sector_analysis(settings, session_factory=session_factory, registry=registry, control=control)
        )
        init_value_analysis_api(build_value_analysis(settings, registry=registry, control=control))
        # TEFAS funds. No session factory: the whole context comes from
        # market-data-svc over HTTP, never a cross-service database read.
        init_fund_analysis_api(build_fund_analysis(settings, registry=registry, control=control))
        init_squeeze_analysis_api(
            build_squeeze_analysis(settings, session_factory=session_factory, registry=registry, control=control)
        )

        # Markets → chart-bot plan proposals (operator tooling; same context
        # sources as market-analysis, fail-closed validated trade ladders —
        # nothing executes from this service).
        init_bot_plan_api(build_bot_plan(settings, session_factory=session_factory, registry=registry, control=control))

        # Always start the loop (if the LLM backend is available); on/off is now a
        # runtime control decision the loop gates on, not a boot-time flag.
        tasks: list[asyncio.Task[None]] = []
        runner = build_runner(settings, nats=get_nats(), session_factory=session_factory)
        if runner is not None:
            tasks.append(asyncio.create_task(_cycle_loop(runner, control, settings), name="research-cycle"))
            worker = build_outcome_worker(settings, session_factory=session_factory)
            tasks.append(asyncio.create_task(_outcome_loop(worker, _OUTCOME_INTERVAL_S), name="research-outcome"))

        # News feature (research/operator tooling; DB + HTTP only, no NATS).
        news: NewsComponents | None = None
        if settings.news_enabled:
            news = build_news(settings, session_factory=session_factory, registry=registry, control=control)
            init_news_api(news.api_context)
            tasks.append(
                asyncio.create_task(
                    _news_ingest_loop(news.ingest_worker, settings.news_poll_interval_s),
                    name="news-ingest",
                )
            )
            if news.analysis_worker is not None:
                tasks.append(
                    asyncio.create_task(
                        _news_analysis_loop(news.analysis_worker, settings.news_analysis_poll_s),
                        name="news-analysis",
                    )
                )
            # Calibration needs only the DB — runs even when no LLM is available
            # (there may be historical analyses left to score).
            tasks.append(
                asyncio.create_task(
                    _news_calibration_loop(news.calibration_worker, _OUTCOME_INTERVAL_S),
                    name="news-calibration",
                )
            )

        _ready = True
        state = await control.get_state()
        logger.info(
            "llm_research_svc_ready",
            enabled=state.enabled,
            model=state.model,
            backend=settings.llm_backend,
            shadow_only=settings.shadow_only,
            cycle_interval_s=settings.cycle_interval_s,
            background_tasks=len(tasks),
        )

        yield

        _ready = False
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        if news is not None:
            await news.fetcher.aclose()
        await engine.dispose()


def status_snapshot(cfg: LLMResearchSettings, state: ControlState | None = None) -> dict[str, Any]:
    """Operator-facing liveness + config snapshot. Reports the *active* model."""
    if state is not None:
        enabled, model, backend = state.enabled, state.model, state.backend
    else:
        enabled = cfg.enabled
        model = cfg.ollama_model if cfg.llm_backend == "ollama" else cfg.classify_model
        backend = cfg.llm_backend
    return {
        "service": "llm-research-svc",
        "status": "ready" if _ready else "starting",
        "shadow_only": cfg.shadow_only,
        "enabled": enabled,
        "backend": backend,
        "model": model,
        "timestamp": get_clock().now().isoformat(),
    }


class ControlUpdate(BaseModel):
    """Partial update for runtime control; omitted fields are unchanged."""

    enabled: bool | None = None
    model: str | None = None
    backend: str | None = None


def _control_view(cfg: LLMResearchSettings, state: ControlState | None) -> dict[str, Any]:
    view: dict[str, Any] = {
        "enabled": state.enabled if state else cfg.enabled,
        "model": state.model if state else cfg.ollama_model,
        "backend": state.backend if state else cfg.llm_backend,
        "allowed_models": _control.allowed_models if _control else cfg.allowed_model_list,
    }
    if _registry is not None:
        view["allowed_backends"] = _registry.available()
        defaults = _registry.default_models()
        view["backends"] = {
            name: {"models": models, "default_model": defaults.get(name, "")}
            for name, models in _registry.models_by_backend().items()
        }
    else:
        view["allowed_backends"] = [view["backend"]]
        view["backends"] = {view["backend"]: {"models": view["allowed_models"], "default_model": view["model"]}}
    return view


def create_app(settings: LLMResearchSettings | None = None) -> FastAPI:
    """Create the FastAPI app with standard hardening + status/control endpoints."""
    cfg = settings or LLMResearchSettings()

    app = FastAPI(title="LLM Research Service", version=_VERSION, lifespan=lifespan)

    apply_standard_hardening(
        app,
        service_name="llm-research-svc",
        version=_VERSION,
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    @app.get("/status")
    async def status() -> dict[str, Any]:
        state = await _control.get_state() if _control is not None else None
        return status_snapshot(cfg, state)

    @app.get("/control")
    async def get_control() -> dict[str, Any]:
        state = await _control.get_state() if _control is not None else None
        return _control_view(cfg, state)

    @app.post("/control")
    async def set_control(update: ControlUpdate) -> dict[str, Any]:
        if _control is None:
            raise HTTPException(status_code=503, detail="control not initialized")
        try:
            state = await _control.set_state(enabled=update.enabled, model=update.model, backend=update.backend)
        except (ModelNotAllowedError, BackendNotAllowedError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _control_view(cfg, state)

    app.include_router(news_router)
    app.include_router(narrative_analysis_router)
    app.include_router(market_analysis_router)
    app.include_router(squeeze_analysis_router)
    app.include_router(equity_sector_analysis_router)
    app.include_router(value_analysis_router)
    app.include_router(fund_analysis_router)
    app.include_router(earnings_analysis_router)
    app.include_router(bot_plan_router)

    return app


app = create_app()
