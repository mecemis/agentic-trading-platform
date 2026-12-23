"""API Gateway — BFF for dashboard (FastAPI + WebSocket).

The API gateway is the single entry point for the dashboard frontend.
It proxies admin control actions to downstream services, aggregates
data for dashboard views, and publishes audit events for all admin actions.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from platform_security import InMemoryRateLimiter, RateLimitExceeded

from api_gateway.config import ApiGatewaySettings
from api_gateway.routes.admin import init_admin_routes
from api_gateway.routes.admin import router as admin_router
from api_gateway.routes.advisor import init_advisor_routes
from api_gateway.routes.advisor import router as advisor_router
from api_gateway.routes.market_analysis import init_market_analysis_routes
from api_gateway.routes.market_analysis import router as market_analysis_router
from api_gateway.routes.narrative_analysis import init_narrative_analysis_routes
from api_gateway.routes.narrative_analysis import router as narrative_analysis_router
from api_gateway.routes.news import init_news_routes
from api_gateway.routes.news import router as news_router
from api_gateway.routes.ops import init_ops_routes
from api_gateway.routes.ops import router as ops_router
from api_gateway.routes.query import init_query_routes
from api_gateway.routes.query import router as query_router
from api_gateway.routes.squeeze_analysis import init_squeeze_analysis_routes
from api_gateway.routes.squeeze_analysis import router as squeeze_analysis_router
from api_gateway.routes.strategies import gates_router as promotion_gates_router
from api_gateway.routes.strategies import init_strategy_routes
from api_gateway.routes.strategies import router as strategies_router
from api_gateway.routes.watchlist import init_watchlist_routes
from api_gateway.routes.watchlist import router as watchlist_router
from api_gateway.service_auth import build_downstream_client
from api_gateway.service_urls import ServiceURLs
from api_gateway.ws_candles import router as ws_candles_router
from api_gateway.ws_candles import start_candle_stream
from platform_config import get_clock
from platform_config.nats_client import get_nats
from platform_config.service import service_lifespan
from platform_observability import (
    CorrelationIdMiddleware,
    HealthCheckResult,
    HealthRegistry,
    get_logger,
    register_health_endpoints,
    register_metrics_endpoint,
)
from platform_observability.metrics import (
    auth_failures_total,
    http_request_duration_seconds,
    http_requests_total,
)

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Service startup and shutdown.

    Initializes:
      1. Platform infrastructure (NATS) via service_lifespan
      2. httpx.AsyncClient for downstream service calls, signed as the gateway
      3. Route dependencies for admin and query routers
    """
    settings = ApiGatewaySettings()
    urls = ServiceURLs()

    async with service_lifespan(
        app,
        service_name="api-gateway",
        settings=settings,
        setup_db=False,
        setup_nats=True,
    ):
        # One shared HTTP client for all downstream calls, signed with the
        # gateway's own service token (see service_auth).
        async with build_downstream_client() as http_client:
            # Wire up route dependencies
            init_admin_routes(urls, http_client, operator_name=settings.operator_name)
            init_strategy_routes(urls, http_client, operator_name=settings.operator_name)
            init_query_routes(urls, http_client)
            init_ops_routes(urls, http_client)
            init_news_routes(urls, http_client)
            init_narrative_analysis_routes(urls, http_client)
            init_advisor_routes(urls, http_client)
            init_market_analysis_routes(urls, http_client)
            init_squeeze_analysis_routes(urls, http_client)
            init_watchlist_routes(urls, http_client)

            # Live candle fan-out: NATS market.candle.closed.> → /ws/candles
            await start_candle_stream(get_nats())

            logger.info(
                "api_gateway_ready",
                cors_origins=settings.cors_origins,
            )

            yield


def create_app() -> FastAPI:
    """Create the FastAPI application."""
    settings = ApiGatewaySettings()

    app = FastAPI(
        title="API Gateway",
        version="0.1.0",
        description=(
            "Backend For Frontend (BFF) serving the dashboard. "
            "Proxies admin control actions and aggregates data from "
            "multiple downstream services."
        ),
        lifespan=lifespan,
    )

    # Correlation IDs must be bound BEFORE any other middleware that logs,
    # so every log line inside the request pipeline carries the ID.
    app.add_middleware(CorrelationIdMiddleware)

    # CORS middleware for dashboard frontend
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Per-process sliding-window rate limiter keyed by client IP.
    limiter = InMemoryRateLimiter(
        limit=settings.rate_limit_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )

    @app.middleware("http")
    async def rate_limit_and_metrics(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # Skip limiter for health/readiness probes — they must never fail.
        path = request.url.path
        if path in {"/health", "/ready", "/startup", "/metrics"}:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        try:
            limiter.check(client_ip)
        except RateLimitExceeded:
            auth_failures_total.labels(service="api-gateway", reason="rate_limited").inc()
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded"},
            )

        start = get_clock().now().timestamp()
        response = await call_next(request)
        duration = get_clock().now().timestamp() - start
        http_requests_total.labels(
            service="api-gateway",
            method=request.method,
            path=path,
            status=str(response.status_code),
        ).inc()
        http_request_duration_seconds.labels(
            service="api-gateway",
            method=request.method,
            path=path,
        ).observe(duration)
        return response

    # Standard health/readiness/startup endpoints
    registry = HealthRegistry(service_name="api-gateway", version=app.version)

    async def _check_clock() -> HealthCheckResult:
        get_clock().now()  # proves the clock is wired
        return HealthCheckResult(name="clock", status="ok")

    registry.register_readiness(_check_clock)
    registry.register_startup(_check_clock)
    register_health_endpoints(app, registry)
    register_metrics_endpoint(app)

    # Include routers
    app.include_router(admin_router)
    app.include_router(strategies_router)
    app.include_router(promotion_gates_router)
    app.include_router(query_router)
    app.include_router(ops_router)
    app.include_router(news_router)
    app.include_router(narrative_analysis_router)
    app.include_router(advisor_router)
    app.include_router(market_analysis_router)
    app.include_router(squeeze_analysis_router)
    app.include_router(watchlist_router)

    app.include_router(ws_candles_router)

    return app


app = create_app()
