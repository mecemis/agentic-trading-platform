"""Evaluation Service — Computes strategy performance metrics."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from platform_security import JWTSettings

from evaluation_svc.config import EvaluationSettings
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Service startup and shutdown."""
    logger.info("service_starting", service="evaluation-svc")
    yield
    logger.info("service_stopping", service="evaluation-svc")


def create_app(
    settings: EvaluationSettings | None = None,
    jwt_settings: JWTSettings | None = None,
) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    eval_settings = settings or EvaluationSettings()
    jwt = jwt_settings or JWTSettings()

    app = FastAPI(
        title="Evaluation Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="evaluation-svc",
        version="0.1.0",
        rate_limit_requests=eval_settings.rate_limit_requests,
        rate_limit_window_seconds=eval_settings.rate_limit_window_seconds,
    )

    from evaluation_svc.routes import build_router

    app.include_router(build_router(jwt_settings=jwt, auth_required=eval_settings.auth_required))

    return app


app = create_app()
