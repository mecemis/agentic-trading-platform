"""Reusable service lifecycle for FastAPI services."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from platform_config.database import close_db, init_db
from platform_config.nats_client import get_nats
from platform_config.settings import PlatformSettings
from platform_observability import get_logger, setup_logging

logger = get_logger(__name__)


@asynccontextmanager
async def service_lifespan(
    app: FastAPI,
    *,
    service_name: str,
    settings: PlatformSettings | None = None,
    setup_db: bool = True,
    setup_nats: bool = True,
) -> AsyncGenerator[None, None]:
    """Standard service startup/shutdown lifecycle.

    Usage in main.py:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            async with service_lifespan(app, service_name="market-data-svc", settings=settings):
                yield
    """
    if settings is None:
        settings = PlatformSettings()

    setup_logging(service_name, settings.log_level, settings.log_format)
    logger.info("service_starting", service=service_name, env=settings.trading_env)

    if setup_db:
        init_db(settings.database_url)

    if setup_nats:
        bus = get_nats()
        await bus.connect(settings.nats_url)

    yield

    if setup_nats:
        await get_nats().close()
    if setup_db:
        await close_db()

    logger.info("service_stopped", service=service_name)
