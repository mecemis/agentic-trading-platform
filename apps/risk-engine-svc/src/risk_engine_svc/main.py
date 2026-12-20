"""Risk Engine Service — Synchronous risk gate, two-tier checks.

This is the MOST CRITICAL service in the platform. Every trade intent
must pass through it before execution. The design philosophy is
FAIL-CLOSED: if anything goes wrong, the verdict is REJECT.

Architecture:
  - Called synchronously via HTTP POST (not event-driven for the approval path)
  - Must respond within 500ms (200ms in production)
  - Two-tier risk checks: Tier 1 (per-intent) + Tier 2 (portfolio composition)
  - Publishes audit events to NATS after each decision
  - Maintains kill switch state
  - Uses Redis for fast state lookups, PostgreSQL as fallback
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import redis.asyncio as aioredis
from fastapi import FastAPI
from platform_security import JWTSettings

from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.drawdown_tracker import DrawdownTracker

if TYPE_CHECKING:
    from risk_engine_svc.state import RiskStateManager

logger = get_logger(__name__)

# The risk engine gates paper orders only.
_TRACKED_ENVIRONMENTS = ["paper"]


async def start_drawdown_tracker(state_manager: RiskStateManager, cfg: RiskEngineSettings) -> DrawdownTracker:
    """Start polling portfolio-state-svc so peak equity and drawdown stay current.

    Without it ``peak_equity`` stays 0: the drawdown gate never binds and
    the daily-loss gate cannot size its percentage limit.
    """
    tracker = DrawdownTracker(
        state_manager,
        portfolio_url=cfg.portfolio_state_url,
        poll_interval_s=cfg.drawdown_poll_interval_s,
    )
    await tracker.start(_TRACKED_ENVIRONMENTS)
    return tracker


def create_app(
    settings: RiskEngineSettings | None = None,
    jwt_settings: JWTSettings | None = None,
) -> FastAPI:
    """Create the FastAPI application with standard hardening.

    The risk engine is the synchronous gate on the critical path.
    ``apply_standard_hardening`` installs correlation-ID middleware,
    rate limiting, Prometheus metrics, and the standard health-probe
    triple (``/health``, ``/ready``, ``/startup``).
    """
    cfg = settings or RiskEngineSettings()
    jwt = jwt_settings or JWTSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Service startup and shutdown.

        Initializes:
          1. Platform infrastructure (DB, NATS) via service_lifespan
          2. Redis client for fast risk state lookups
          3. RiskEngine with configured thresholds
          4. RiskStateManager with Redis + DB fallback
        """
        from platform_config.service import service_lifespan
        from risk_engine_svc.engine import RiskEngine
        from risk_engine_svc.exposure import ExposureTracker
        from risk_engine_svc.state import RiskStateManager

        async with service_lifespan(
            app,
            service_name="risk-engine-svc",
            settings=cfg,
            setup_db=True,
            setup_nats=True,
        ):
            # Initialize Redis client
            redis_client: aioredis.Redis | None = None
            try:
                redis_client = aioredis.from_url(
                    cfg.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=2.0,
                    socket_timeout=1.0,
                )
                await redis_client.ping()
                logger.info("redis_connected", url=cfg.redis_url)
            except Exception as exc:
                logger.warning(
                    "redis_connection_failed",
                    url=cfg.redis_url,
                    error=str(exc),
                    fallback="PostgreSQL only",
                )
                redis_client = None

            engine = RiskEngine(cfg)
            state_manager = RiskStateManager(
                redis_client=redis_client,
                redis_ttl_s=cfg.redis_state_ttl_s,
            )

            # Stash on app.state for routes to access
            app.state.risk_engine = engine
            app.state.state_manager = state_manager
            app.state.risk_settings = cfg

            # Subscribe to fills and keep risk_state.{open_position_count,
            # gross_exposure, net_exposure} truthful. Without this the
            # MAX_CONCURRENT_POSITIONS gate is decorative — see
            # ``exposure.py`` for the design rationale. The risk engine
            # executes paper orders only; adding another environment
            # here is cheap.
            exposure_tracker = ExposureTracker(state_manager=state_manager)
            try:
                await exposure_tracker.start(_TRACKED_ENVIRONMENTS)
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "exposure_tracker_start_failed",
                    error=str(exc),
                    note=("Risk engine will continue operating but exposure-related caps may not bind. Investigate."),
                )
            app.state.exposure_tracker = exposure_tracker

            drawdown_tracker = await start_drawdown_tracker(state_manager, cfg)
            app.state.drawdown_tracker = drawdown_tracker

            logger.info(
                "risk_engine_initialized",
                timeout_ms=cfg.timeout_ms,
                max_daily_loss_pct=cfg.max_daily_loss_pct,
                max_drawdown_pct=cfg.max_drawdown_pct,
                max_concurrent_positions=cfg.max_concurrent_positions,
                max_notional=cfg.max_notional,
            )

            yield

            await drawdown_tracker.stop()
            if redis_client is not None:
                await redis_client.close()
                logger.info("redis_disconnected")
            logger.info("risk_engine_shutdown_complete")

    app = FastAPI(
        title="Risk Engine Service",
        version="0.1.0",
        description=(
            "Synchronous risk gate for the crypto trading platform. "
            "Every trade intent must pass through this service before execution. "
            "Fail-closed by design."
        ),
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="risk-engine-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    from risk_engine_svc.routes import build_router

    app.include_router(
        build_router(
            jwt_settings=jwt,
            auth_required=cfg.auth_required,
            app=app,
        )
    )

    return app


app = create_app()
