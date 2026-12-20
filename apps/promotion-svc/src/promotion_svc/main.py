"""Promotion Service — Manages strategy promotion workflow."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from fastapi import FastAPI
from platform_security import JWTSettings
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_config.database import close_db, get_engine, init_db
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening
from promotion_svc.config import PromotionSettings
from promotion_svc.store import (
    CandidateStore,
    InMemoryCandidateStore,
    PostgresCandidateStore,
)

logger = get_logger(__name__)


def _build_lifespan(
    *, settings: PromotionSettings, owns_db: bool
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
            if owns_db:
                await close_db()
            logger.info("service_stopping", service="promotion-svc")

    return lifespan


def create_app(
    settings: PromotionSettings | None = None,
    jwt_settings: JWTSettings | None = None,
    store: CandidateStore | None = None,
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

    The in-memory fallback is a hard operational footgun in production
    — startup logs ``durable_store=False`` and the settings flag
    ``use_postgres_store`` must be explicitly set to True. A future
    change can make that the default once every environment is known
    to have Postgres provisioned.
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

    app = FastAPI(
        title="Promotion Service",
        version="0.1.0",
        lifespan=_build_lifespan(settings=cfg, owns_db=owns_db),
    )

    apply_standard_hardening(
        app,
        service_name="promotion-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    from promotion_svc.routes import build_router

    app.include_router(
        build_router(
            store=candidate_store,
            jwt_settings=jwt,
            auth_required=cfg.auth_required,
        )
    )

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
