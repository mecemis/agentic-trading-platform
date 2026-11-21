"""API Gateway — BFF for dashboard (FastAPI + WebSocket).

The API gateway is the single entry point for the dashboard frontend.
It proxies admin control actions to downstream services, aggregates
data for dashboard views, and publishes audit events for all admin actions.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from platform_security import InMemoryRateLimiter, RateLimitExceeded

from api_gateway.config import ApiGatewaySettings
from api_gateway.routes.accounts import init_accounts_routes
from api_gateway.routes.accounts import router as accounts_router
from api_gateway.routes.admin import init_admin_routes
from api_gateway.routes.admin import router as admin_router
from api_gateway.routes.bist import init_bist_routes
from api_gateway.routes.bist import router as bist_router
from api_gateway.routes.bot_plans import init_bot_plan_routes
from api_gateway.routes.bot_plans import router as bot_plans_router
from api_gateway.routes.chart_bots import init_chart_bot_routes
from api_gateway.routes.chart_bots import router as chart_bots_router
from api_gateway.routes.earnings_analysis import init_earnings_analysis_routes
from api_gateway.routes.earnings_analysis import router as earnings_analysis_router
from api_gateway.routes.equity_sector_analysis import init_equity_sector_analysis_routes
from api_gateway.routes.equity_sector_analysis import router as equity_sector_analysis_router
from api_gateway.routes.fund_analysis import init_fund_analysis_routes
from api_gateway.routes.fund_analysis import router as fund_analysis_router
from api_gateway.routes.fundamentals import init_fundamentals_routes
from api_gateway.routes.fundamentals import router as fundamentals_router
from api_gateway.routes.funds import init_funds_routes
from api_gateway.routes.funds import router as funds_router
from api_gateway.routes.macro_attribution import init_macro_attribution_routes
from api_gateway.routes.macro_attribution import router as macro_attribution_router
from api_gateway.routes.market_analysis import init_market_analysis_routes
from api_gateway.routes.market_analysis import router as market_analysis_router
from api_gateway.routes.market_regime import init_market_regime_routes
from api_gateway.routes.market_regime import router as market_regime_router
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
from api_gateway.routes.trading import init_trading_routes
from api_gateway.routes.trading import router as trading_router
from api_gateway.routes.us_fundamentals import init_us_fundamentals_routes
from api_gateway.routes.us_fundamentals import router as us_fundamentals_router
from api_gateway.routes.value_analysis import init_value_analysis_routes
from api_gateway.routes.value_analysis import router as value_analysis_router
from api_gateway.routes.value_screen import init_value_screen_routes
from api_gateway.routes.value_screen import router as value_screen_router
from api_gateway.routes.watchlist import init_watchlist_routes
from api_gateway.routes.watchlist import router as watchlist_router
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
async def lifespan(app: FastAPI):
    """Service startup and shutdown.

    Initializes:
      1. Platform infrastructure (NATS) via service_lifespan
      2. httpx.AsyncClient for downstream service calls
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
        # Create a shared HTTP client for all downstream calls
        async with httpx.AsyncClient() as http_client:
            # Wire up route dependencies
            init_admin_routes(urls, http_client)
            init_accounts_routes(urls, http_client)
            init_trading_routes(urls, http_client)
            init_query_routes(urls, http_client)
            init_ops_routes(urls, http_client)
            init_news_routes(urls, http_client)
            init_narrative_analysis_routes(urls, http_client)
            init_market_analysis_routes(urls, http_client)
            init_squeeze_analysis_routes(urls, http_client)
            init_equity_sector_analysis_routes(urls, http_client)
            init_earnings_analysis_routes(urls, http_client)
            init_bot_plan_routes(urls, http_client)
            init_chart_bot_routes(urls, http_client)
            init_watchlist_routes(urls, http_client)
            init_funds_routes(urls, http_client)
            init_bist_routes(urls, http_client)
            init_us_fundamentals_routes(urls, http_client)
            init_fundamentals_routes(urls, http_client)
            init_value_screen_routes(urls, http_client)
            init_macro_attribution_routes(urls, http_client)
            init_market_regime_routes(urls, http_client)
            init_value_analysis_routes(urls, http_client)
            init_fund_analysis_routes(urls, http_client)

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
    async def rate_limit_and_metrics(request: Request, call_next):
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
    app.include_router(accounts_router)
    app.include_router(trading_router)
    app.include_router(query_router)
    app.include_router(ops_router)
    app.include_router(news_router)
    app.include_router(narrative_analysis_router)
    app.include_router(market_analysis_router)
    app.include_router(squeeze_analysis_router)
    app.include_router(equity_sector_analysis_router)
    app.include_router(earnings_analysis_router)
    app.include_router(bot_plans_router)
    app.include_router(chart_bots_router)
    app.include_router(watchlist_router)

    # TEFAS funds (read-only research surface; no order path behind it)
    app.include_router(funds_router)
    # Borsa İstanbul shares — same shape: data only, no order path.
    app.include_router(bist_router)
    app.include_router(us_fundamentals_router)
    app.include_router(fundamentals_router)
    app.include_router(value_screen_router)
    app.include_router(macro_attribution_router)
    app.include_router(market_regime_router)
    app.include_router(value_analysis_router)
    app.include_router(fund_analysis_router)
    app.include_router(ws_candles_router)

    return app


app = create_app()
