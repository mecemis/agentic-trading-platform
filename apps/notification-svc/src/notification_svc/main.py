"""Notification Service — operator notifications.

Two inputs, one delivery model (journal guaranteed, Slack best-effort):
  * Alertmanager webhook (``/api/v1/alerts/webhook``) for Prometheus alerts.
  * NATS events (kill switch, strategy promotions, admin actions) via
    :class:`EventConsumer`, connected in the background so the webhook never
    depends on the broker being up.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from platform_security import JWTSettings

from notification_svc.config import NotificationSettings
from notification_svc.event_consumer import EventConsumer
from notification_svc.feed_routes import build_feed_router
from notification_svc.routes import router as alerts_router
from platform_config import get_clock
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)

SERVICE_NAME = "notification-svc"
VERSION = "0.1.0"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start the event consumer with the app and stop it on shutdown."""
    settings: NotificationSettings = app.state.settings
    # NATS is owned by the consumer (background connect with retry), not by
    # service_lifespan, whose connect would fail startup while NATS is down.
    async with service_lifespan(app, service_name=SERVICE_NAME, settings=settings, setup_db=False, setup_nats=False):
        consumer = EventConsumer(settings) if settings.events_enabled else None
        app.state.event_consumer = consumer
        if consumer is not None:
            consumer.start()
        try:
            yield
        finally:
            if consumer is not None:
                await consumer.stop()
            app.state.event_consumer = None


def create_app(settings: NotificationSettings | None = None, jwt_settings: JWTSettings | None = None) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or NotificationSettings()

    app = FastAPI(
        title="Notification Service",
        version=VERSION,
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name=SERVICE_NAME,
        version=VERSION,
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    # Routes read runtime settings (journal paths, Slack webhook) from
    # app.state so tests can inject their own NotificationSettings.
    app.state.settings = cfg
    app.state.event_consumer = None
    app.include_router(alerts_router)
    app.include_router(build_feed_router(jwt_settings=jwt_settings or JWTSettings(), auth_required=cfg.auth_required))

    @app.get("/status")
    async def status() -> dict[str, Any]:
        """Report the event consumer's state (separate from /health liveness)."""
        consumer: EventConsumer | None = app.state.event_consumer
        events: dict[str, Any] = {"enabled": False} if consumer is None else {"enabled": True, **consumer.status}
        return {
            "service": SERVICE_NAME,
            "timestamp": get_clock().now().isoformat(),
            "events": events,
        }

    return app


app = create_app()
