"""Notification Service — Alerts via Slack, email."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from notification_svc.config import NotificationSettings
from notification_svc.routes import router as alerts_router
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Service startup and shutdown."""
    logger.info("service_starting", service="notification-svc")
    # TODO: Initialize NATS connection
    # TODO: Initialize service-specific resources
    yield
    # TODO: Graceful shutdown
    logger.info("service_stopping", service="notification-svc")


def create_app(settings: NotificationSettings | None = None) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or NotificationSettings()

    app = FastAPI(
        title="Notification Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="notification-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    # Routes read runtime settings (journal path, Slack webhook) from
    # app.state so tests can inject their own NotificationSettings.
    app.state.settings = cfg
    app.include_router(alerts_router)

    return app


app = create_app()
