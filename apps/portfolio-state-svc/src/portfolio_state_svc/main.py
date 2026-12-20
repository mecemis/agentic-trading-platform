"""Portfolio State Service -- single owner of portfolio state.

Maintains canonical positions, balances, exposure calculations, and
capital allocation. Subscribes to NATS events for updates, provides
synchronous HTTP API for other services to query state, and publishes
periodic analytics events.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI

from platform_config import get_nats
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.outbox import build_dispatcher
from portfolio_state_svc.routes import init_routes, router
from portfolio_state_svc.service import PortfolioStateService

logger = get_logger(__name__)

SERVICE_NAME = "portfolio-state-svc"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Service startup and shutdown.

    Initializes:
      1. Platform infrastructure (DB, NATS) via service_lifespan
      2. Redis client for caching analytics
      3. PortfolioStateService with NATS subscriptions + analytics loop
      4. Route dependencies
    """
    settings = PortfolioStateSettings()

    async with service_lifespan(
        app,
        service_name=SERVICE_NAME,
        settings=settings,
        setup_db=True,
        setup_nats=True,
    ):
        # Initialize Redis client for analytics caching
        redis_client: aioredis.Redis | None = None
        try:
            redis_client = aioredis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=2.0,
                socket_timeout=1.0,
            )
            await redis_client.ping()
            logger.info("redis_connected", url=settings.redis_url)
        except Exception as exc:
            logger.warning(
                "redis_connection_failed",
                url=settings.redis_url,
                error=str(exc),
                fallback="No analytics caching",
            )
            redis_client = None

        # Initialize the portfolio state service
        service = PortfolioStateService(
            settings=settings,
            redis_client=redis_client,
        )

        # Wire up routes before starting subscriptions
        init_routes(service)

        # Start NATS subscriptions and analytics loop
        await service.start()

        # Start the outbox dispatcher AFTER NATS+DB are up and AFTER
        # the service loop has begun enqueueing rows. Stopping the
        # dispatcher before the service loop on shutdown (finally
        # block below) keeps in-flight enqueues from racing the
        # dispatcher's drain.
        dispatcher = build_dispatcher(get_nats())
        await dispatcher.start()
        logger.info("portfolio_state_outbox_dispatcher_started")

        logger.info(
            "portfolio_state_service_initialized",
            trading_env=settings.trading_env,
            snapshot_interval_s=settings.snapshot_interval_s,
            analytics_cache_ttl_s=settings.analytics_cache_ttl_s,
        )

        watchdog_task: asyncio.Task[None] | None = None
        watchdog_engine = None

        if settings.watchdog_enabled:
            from platform_config import get_clock
            from portfolio_state_svc.watchdog.scheduler import (
                run_forever as run_watchdog,
            )
            from portfolio_state_svc.watchdog.wiring import (
                build_default_watchdog_deps,
            )

            deps, watchdog_engine = build_default_watchdog_deps(
                settings,
                clock=get_clock().now,
                nats_bus=get_nats(),
            )
            watchdog_task = asyncio.create_task(
                run_watchdog(deps, settings=settings),
                name="portfolio-state-watchdog",
            )
            logger.info(
                "watchdog_enabled",
                interval_seconds=settings.watchdog_interval_seconds,
            )
        else:
            logger.info("watchdog_disabled")

        try:
            yield
        finally:
            # Graceful shutdown:
            #   1. Stop the analytics loop -> no more enqueues.
            #   2. Stop the dispatcher -> any rows it hasn't drained
            #      stay pending and will be picked up on next boot,
            #      because the outbox table is durable.
            #   3. Cancel the watchdog task and dispose its engine.
            #   4. Close Redis.
            await service.stop()

            await dispatcher.stop()
            logger.info("portfolio_state_outbox_dispatcher_stopped")

            if watchdog_task is not None:
                watchdog_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watchdog_task
            if watchdog_engine is not None:
                await watchdog_engine.dispose()

            if redis_client is not None:
                await redis_client.close()
                logger.info("redis_disconnected")

            logger.info("portfolio_state_shutdown_complete")


def create_app(settings: PortfolioStateSettings | None = None) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or PortfolioStateSettings()

    app = FastAPI(
        title="Portfolio State Service",
        version="0.1.0",
        description=(
            "Single owner of portfolio state: positions, balances, exposure "
            "calculations, and capital allocation. Provides synchronous HTTP "
            "API for other services to query state."
        ),
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name=SERVICE_NAME,
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    # Include portfolio routes
    app.include_router(router)

    return app


app = create_app()
