"""Promotion Service — Manages strategy promotion workflow."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import httpx
from fastapi import FastAPI
from platform_security import JWTSettings, Role
from platform_security.service_token import ServiceTokenAuth
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_config.database import close_db, get_engine, init_db
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening
from promotion_svc.clients import Backtests, HttpBacktests, HttpRegistry, Registry
from promotion_svc.config import PromotionSettings
from promotion_svc.gate_settings import GateSettingsStore, InMemoryGateSettingsStore, PostgresGateSettingsStore
from promotion_svc.store import (
    CandidateStore,
    InMemoryCandidateStore,
    PostgresCandidateStore,
)

logger = get_logger(__name__)

#: promotion-svc's subject on its calls to the registry and backtest-engine.
PROMOTION_SUBJECT = "promotion-svc"


def _build_lifespan(
    *, settings: PromotionSettings, owns_db: bool, http: httpx.AsyncClient | None = None
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build a lifespan context that owns the DB engine only when needed.

    ``owns_db`` is True whenever we instantiated a PostgresCandidateStore
    ourselves in :func:`create_app`. Tests inject their own store and
    must not have us touch the real database, so ``owns_db`` is False
    for them and this lifespan becomes a no-op around the yield.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "service_starting",
            service="promotion-svc",
            env=settings.trading_env,
            durable_store=owns_db,
        )
        if owns_db:
            init_db(settings.database_url)
        try:
            yield
        finally:
            if http is not None:
                await http.aclose()
            if owns_db:
                await close_db()
            logger.info("service_stopping", service="promotion-svc")

    return lifespan


def create_app(
    settings: PromotionSettings | None = None,
    jwt_settings: JWTSettings | None = None,
    store: CandidateStore | None = None,
    registry: Registry | None = None,
    backtests: Backtests | None = None,
    gate_store: GateSettingsStore | None = None,
) -> FastAPI:
    """Create the FastAPI application with standard hardening.

    Candidate store selection:

    * If a ``store`` is explicitly passed (tests, custom wiring), use it.
    * Else if ``settings.use_postgres_store`` is True, instantiate a
      :class:`PostgresCandidateStore` bound to the shared engine and
      take ownership of the DB engine lifecycle via the lifespan.
    * Else fall back to :class:`InMemoryCandidateStore` so ``uvicorn
      promotion_svc.main:app`` still boots without Postgres for quick
      local iteration.

    The Postgres store is the default: promotion-svc is the only writer
    of a strategy's stage, so its candidates must survive a restart.

    ``registry`` and ``backtests`` default to HTTP clients that sign each
    request with promotion-svc's own service token (role ``promotion``).
    """
    cfg = settings or PromotionSettings()
    jwt = jwt_settings or JWTSettings()

    candidate_store: CandidateStore
    owns_db = False
    if store is not None:
        candidate_store = store
    elif cfg.use_postgres_store:
        # Engine is initialised inside the lifespan; the sessionmaker
        # defers looking up the engine until first use, so the store
        # can be constructed before ``init_db`` runs.
        candidate_store = PostgresCandidateStore(
            session_factory=_DeferredSessionFactory(),
        )
        owns_db = True
    else:
        candidate_store = InMemoryCandidateStore()
        logger.warning(
            "promotion_svc_using_inmemory_store",
            reason=(
                "PROMOTION_USE_POSTGRES_STORE is false. Candidates will "
                "be lost on restart. DO NOT use this configuration "
                "past local development."
            ),
        )

    # Saved gate thresholds live beside the candidates: Postgres when the
    # candidates do, in memory otherwise (tests, quick local runs).
    if gate_store is None:
        gate_store = (
            PostgresGateSettingsStore(session_factory=_DeferredSessionFactory())
            if owns_db
            else InMemoryGateSettingsStore()
        )

    http: httpx.AsyncClient | None = None
    if registry is None or backtests is None:
        http = httpx.AsyncClient(
            auth=ServiceTokenAuth(jwt, subject=PROMOTION_SUBJECT, role=Role.PROMOTION),
            timeout=cfg.downstream_timeout_seconds,
        )
        registry = registry or HttpRegistry(http, cfg.strategy_registry_url)
        backtests = backtests or HttpBacktests(http, cfg.backtest_engine_url)

    app = FastAPI(
        title="Promotion Service",
        version="0.1.0",
        lifespan=_build_lifespan(settings=cfg, owns_db=owns_db, http=http),
    )

    apply_standard_hardening(
        app,
        service_name="promotion-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    from promotion_svc.gate_settings import build_gate_router
    from promotion_svc.routes import build_router
    from promotion_svc.strategy_routes import build_strategy_router

    app.include_router(
        build_router(
            store=candidate_store,
            jwt_settings=jwt,
            auth_required=cfg.auth_required,
        )
    )
    app.include_router(
        build_strategy_router(
            store=candidate_store,
            registry=registry,
            backtests=backtests,
            gates=gate_store,
            jwt_settings=jwt,
            auth_required=cfg.auth_required,
        )
    )
    app.include_router(build_gate_router(store=gate_store, jwt_settings=jwt, auth_required=cfg.auth_required))

    return app


class _DeferredSessionFactory:
    """Async-sessionmaker shim that looks up the shared engine on first use.

    ``init_db`` is called inside the FastAPI lifespan, which runs
    *after* the router (and therefore the store) has been constructed.
    Looking the engine up lazily keeps the store constructor side-effect
    free while still binding to the real engine once the service boots.
    """

    def __init__(self) -> None:
        self._factory: async_sessionmaker[AsyncSession] | None = None

    def __call__(self) -> AsyncSession:
        if self._factory is None:
            engine = get_engine()
            if engine is None:
                raise RuntimeError("promotion-svc database engine not initialised — did the FastAPI lifespan run?")
            self._factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        return self._factory()


app = create_app()
