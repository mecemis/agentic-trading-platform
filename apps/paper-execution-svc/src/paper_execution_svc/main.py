"""Paper Execution Service -- Simulates trade execution for paper trading."""

from __future__ import annotations

from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI
from platform_reliability import (
    IdempotencyStore,
    InMemoryIdempotencyStore,
    RedisIdempotencyStore,
)
from platform_security import JWTSettings

from paper_execution_svc.config import PaperExecutionSettings
from paper_execution_svc.service import PaperExecutionService
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)


def _build_idempotency_store(
    cfg: PaperExecutionSettings,
) -> tuple[IdempotencyStore, aioredis.Redis | None]:
    """Build the paper-exec intent idempotency store.

    Mirrors the live-exec path so a redelivered paper intent after a
    restart is still deduped. Paper has less downside than live (no
    real money) but correctness matters for PnL attribution.
    """
    if cfg.intent_idempotency_backend == "memory":
        logger.warning(
            "paper_idempotency_backend_memory",
            note=(
                "In-memory idempotency store: reservations are lost on "
                "restart. Use backend=redis in long-lived paper runs."
            ),
        )
        return InMemoryIdempotencyStore(), None
    client = aioredis.from_url(
        cfg.redis_url,
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=1.0,
    )
    store = RedisIdempotencyStore(
        redis=client,
        service_name="paper-execution-svc",
        key_prefix="idem:paper",
        fail_open=cfg.intent_idempotency_fail_open,
    )
    return store, client


def create_app(
    settings: PaperExecutionSettings | None = None,
    jwt_settings: JWTSettings | None = None,
    *,
    idempotency_store: IdempotencyStore | None = None,
) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or PaperExecutionSettings()
    jwt = jwt_settings or JWTSettings()

    redis_client: aioredis.Redis | None = None
    if idempotency_store is None:
        idempotency_store, redis_client = _build_idempotency_store(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Service startup and shutdown."""
        async with service_lifespan(
            app,
            service_name="paper-execution-svc",
            settings=cfg,
            setup_db=True,
            setup_nats=True,
        ):
            if redis_client is not None:
                try:
                    await redis_client.ping()
                    logger.info(
                        "paper_idempotency_redis_connected",
                        url=cfg.redis_url,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "paper_idempotency_redis_ping_failed",
                        url=cfg.redis_url,
                        error=str(exc),
                        note="Idempotency fast-path unavailable; relying on DB dedup.",
                    )
            svc = PaperExecutionService(cfg, idempotency_store=idempotency_store)
            await svc.start()
            app.state.paper_execution_service = svc
            try:
                yield
            finally:
                await svc.stop()
                if redis_client is not None:
                    try:
                        await redis_client.close()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("redis_close_failed", error=str(exc))

    app = FastAPI(
        title="Paper Execution Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="paper-execution-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    from paper_execution_svc.routes import build_router

    app.include_router(build_router(jwt_settings=jwt, auth_required=cfg.auth_required))

    return app


app = create_app()
