"""Audit Service — Immutable audit trail.

The audit service is the compliance backbone of the platform. It subscribes
to all audit-relevant NATS events and persists them to an append-only
PostgreSQL table. Every critical action — admin operations, governance
decisions, risk verdicts, order fills — is captured here.

The service also exposes read-only query endpoints for inspecting the
audit log and tracing signal chains through the system.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from audit_svc.config import AuditSettings
from audit_svc.routes import router
from audit_svc.service import AuditService
from platform_config import get_clock
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)

_audit_service: AuditService | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Service startup and shutdown.

    Initializes:
      1. Platform infrastructure (DB, NATS) via service_lifespan
      2. AuditService consumer for event ingestion
    """
    global _audit_service  # noqa: PLW0603

    settings = AuditSettings()

    async with service_lifespan(
        app,
        service_name="audit-svc",
        settings=settings,
        setup_db=True,
        setup_nats=True,
    ):
        # Start the audit event consumer
        _audit_service = AuditService(settings)
        await _audit_service.start()

        logger.info(
            "audit_service_ready",
            batch_size=settings.batch_size,
            flush_interval_s=settings.flush_interval_s,
        )

        yield

        # Graceful shutdown — flush remaining events
        await _audit_service.stop()
        _audit_service = None


def create_app(settings: AuditSettings | None = None) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or AuditSettings()

    app = FastAPI(
        title="Audit Service",
        version="0.1.0",
        description=(
            "Immutable audit trail for the crypto trading platform. "
            "Subscribes to critical events and provides query endpoints "
            "for compliance and forensic analysis."
        ),
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="audit-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    # Include audit query routes
    app.include_router(router)

    @app.get("/status")
    async def status() -> dict[str, Any]:
        """Expose audit consumer status (separate from /health liveness)."""
        clock = get_clock()
        status_info: dict[str, Any] = {
            "status": "running" if _audit_service is not None else "not_ready",
            "service": "audit-svc",
            "timestamp": clock.now().isoformat(),
        }
        if _audit_service is not None:
            status_info["audit_consumer"] = _audit_service.status
        return status_info

    return app


app = create_app()
