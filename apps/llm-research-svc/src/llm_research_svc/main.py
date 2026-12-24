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
from platform_llm.custom_sources import KEY_ENV_PREFIX, CustomSource
from platform_llm.registry import LLMBackendRegistry, build_registry
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import (
    BackendNotAllowedError,
    ControlState,
    ModelNotAllowedError,
    ResearchControl,
)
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
from llm_research_svc.observability import LLM_METRICS
from llm_research_svc.outcome_worker import OutcomeWorker
from llm_research_svc.runner import ResearchRunner
from llm_research_svc.sources import PostgresSourceStore, SourceInUseError, SourceManager, SourceNotFoundError
from llm_research_svc.squeeze_analysis.api import init_squeeze_analysis_api
from llm_research_svc.squeeze_analysis.api import router as squeeze_analysis_router
from llm_research_svc.squeeze_analysis.wiring import build_squeeze_analysis
from llm_research_svc.strategy_draft import init_strategy_draft_api
from llm_research_svc.strategy_draft import router as strategy_draft_router
from llm_research_svc.strategy_draft.wiring import build_strategy_draft
from llm_research_svc.task_llm import PostgresTaskStore, TaskRouting, UnknownTaskError
from llm_research_svc.wiring import (
    build_control,
    build_outcome_worker,
    build_runner,
    classifier_for_job,
    classifier_models,
)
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
_sources: SourceManager | None = None
_tasks: TaskRouting | None = None


async def ensure_research_stream() -> None:
    """Create/update the RESEARCH JetStream stream (idempotent, fail-soft)."""
    try:
        cfg = Streams.RESEARCH
        await get_nats().ensure_stream(name=cfg.name, subjects=cfg.subjects, max_age=cfg.max_age_hours * 3600)
        logger.info("research_stream_ensured", name=cfg.name, subjects=cfg.subjects)
    except Exception as exc:  # noqa: BLE001 — never block startup on stream setup
        logger.warning("research_stream_ensure_failed", error=str(exc), error_type=type(exc).__name__)


async def _cycle_loop(
    runner: ResearchRunner, control: ResearchControl, jobs: TaskRouting, settings: LLMResearchSettings
) -> None:
    """Run cycles when enabled + due, polling control frequently.

    Gates on ``control.enabled`` (pause = skip cycles, zero LLM calls) and swaps
    the classifier when the ``classify`` job's source or model changes — both
    take effect within ``_CONTROL_POLL_S`` rather than a full cycle interval.
    """
    loop = asyncio.get_running_loop()
    next_due = loop.time()
    active: tuple[str, str] | None = None
    while True:
        try:
            state = await control.get_state()
            if state.enabled and loop.time() >= next_due:
                if await jobs.effective("classify") != active:
                    classifier, backend, model = await classifier_for_job(settings, jobs)
                    runner.set_classifier(classifier)
                    active = (backend, model)
                    logger.info("research_model_switched", model=model, backend=backend)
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
    global _ready, _control, _registry, _sources, _tasks  # noqa: PLW0603 — liveness + control/registry/source/job singletons

    settings = LLMResearchSettings()
    # Prefer the platform-common infra vars (DATABASE_URL / NATS_URL) when set,
    # like the other services; fall back to the prefixed settings.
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

        registry = build_registry(settings, metrics=LLM_METRICS)
        _registry = registry
        control = build_control(settings, session_factory=session_factory, registry=registry)
        # Operator-added sources join the registry before the control loads,
        # so a stored choice of one of them is still valid after a restart.
        jobs = TaskRouting(registry=registry, control=control, store=PostgresTaskStore(session_factory))
        sources = SourceManager(
            store=PostgresSourceStore(session_factory),
            registry=registry,
            control=control,
            timeout_s=float(settings.llm_timeout_s),
            metrics=LLM_METRICS,
            tasks=jobs,
        )
        try:
            await sources.load()
        except Exception as exc:  # noqa: BLE001 — the built-in backends still serve
            logger.warning("llm_sources_load_failed", error=str(exc), error_type=type(exc).__name__)
        _sources = sources
        try:
            await control.load()
        except Exception as exc:  # noqa: BLE001 — fall back to env defaults if DB unavailable
            logger.warning("research_control_load_failed", error=str(exc), error_type=type(exc).__name__)
        _control = control
        try:
            await jobs.load()
        except Exception as exc:  # noqa: BLE001 — every job then follows the general choice
            logger.warning("task_llm_load_failed", error=str(exc), error_type=type(exc).__name__)
        _tasks = jobs

        # Narrative Intel → Opportunities AI analysis (operator tooling; reads the
        # materialized narrative snapshots, DB + HTTP only, no NATS, no persistence).
        init_narrative_analysis_api(
            build_narrative_analysis(
                settings, session_factory=session_factory, registry=registry, control=control, routing=jobs
            )
        )

        # Markets → per-pair chart AI analysis (operator tooling; candles from the
        # DB, levels from market-data-svc over HTTP, news from the news store —
        # DB + HTTP only, no NATS, no persistence).
        init_market_analysis_api(
            build_market_analysis(
                settings, session_factory=session_factory, registry=registry, control=control, routing=jobs
            )
        )
        # Strategies → draft a rules strategy from a description (no persistence).
        init_strategy_draft_api(build_strategy_draft(registry=registry, control=control, routing=jobs))
        init_squeeze_analysis_api(
            build_squeeze_analysis(
                settings, session_factory=session_factory, registry=registry, control=control, routing=jobs
            )
        )

        # Always start the loop (if the LLM backend is available); on/off is now a
        # runtime control decision the loop gates on, not a boot-time flag.
        tasks: list[asyncio.Task[None]] = []
        runner = build_runner(settings, nats=get_nats(), session_factory=session_factory)
        if runner is not None:
            tasks.append(asyncio.create_task(_cycle_loop(runner, control, jobs, settings), name="research-cycle"))
            worker = build_outcome_worker(settings, session_factory=session_factory)
            tasks.append(asyncio.create_task(_outcome_loop(worker, _OUTCOME_INTERVAL_S), name="research-outcome"))

        # News feature (research/operator tooling; DB + HTTP only, no NATS).
        news: NewsComponents | None = None
        if settings.news_enabled:
            news = build_news(
                settings, session_factory=session_factory, registry=registry, control=control, routing=jobs
            )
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
        model = classifier_models(cfg)[0]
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


class SourceBody(BaseModel):
    """An OpenAI-compatible source; its name comes from the path."""

    base_url: str
    models: list[str]
    structured_output: str = "json_schema"


class TaskUpdate(BaseModel):
    """A job's own pick; ``backend: null`` returns the job to the general choice."""

    model_config = ConfigDict(extra="forbid")

    backend: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=200)


def _require_tasks() -> TaskRouting:
    if _tasks is None:
        raise HTTPException(status_code=503, detail="AI jobs not initialized")
    return _tasks


async def _task_row(jobs: TaskRouting, task: str) -> dict[str, Any]:
    try:
        rows = {row["task"]: row for row in await jobs.view()}
        return rows[task]
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"no AI job named {task!r}") from exc


def _require_sources() -> SourceManager:
    if _sources is None:
        raise HTTPException(status_code=503, detail="sources not initialized")
    return _sources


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

    @app.get("/control/tasks")
    async def list_tasks() -> dict[str, Any]:
        return {"tasks": await _require_tasks().view()}

    @app.get("/control/tasks/{task}")
    async def get_task(task: str) -> dict[str, Any]:
        """One job's pick and what it runs on; an added source comes with its definition (never a key)."""
        row = await _task_row(_require_tasks(), task)
        source = _sources.source(row["effective_backend"]) if _sources is not None else None
        return {**row, "source": source.model_dump(mode="json") if source is not None else None}

    @app.put("/control/tasks/{task}")
    async def set_task(task: str, update: TaskUpdate) -> dict[str, Any]:
        jobs = _require_tasks()
        try:
            await jobs.set(task, backend=update.backend, model=update.model)
        except UnknownTaskError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ModelNotAllowedError, BackendNotAllowedError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"tasks": await jobs.view()}

    @app.get("/sources")
    async def list_sources() -> dict[str, Any]:
        manager = _require_sources()
        return {"sources": manager.view(), "key_env_prefix": KEY_ENV_PREFIX}

    @app.put("/sources/{name}")
    async def put_source(name: str, body: SourceBody) -> dict[str, Any]:
        manager = _require_sources()
        try:
            source = CustomSource(name=name, **body.model_dump())
        except ValidationError as exc:
            reasons = [{"field": ".".join(str(p) for p in e["loc"]), "reason": e["msg"]} for e in exc.errors()]
            raise HTTPException(status_code=422, detail=reasons) from exc
        await manager.upsert(source)
        return {"sources": manager.view(), "key_env_prefix": KEY_ENV_PREFIX}

    @app.delete("/sources/{name}")
    async def delete_source(name: str) -> dict[str, Any]:
        manager = _require_sources()
        try:
            await manager.delete(name)
        except SourceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SourceInUseError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"sources": manager.view(), "key_env_prefix": KEY_ENV_PREFIX}

    app.include_router(news_router)
    app.include_router(narrative_analysis_router)
    app.include_router(market_analysis_router)
    app.include_router(strategy_draft_router)
    app.include_router(squeeze_analysis_router)

    return app


app = create_app()
