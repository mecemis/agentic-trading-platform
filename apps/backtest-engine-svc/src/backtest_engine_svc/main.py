"""Backtest Engine Service — Runs historical backtests."""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from platform_security import JWTSettings

from backtest_engine_svc.config import BacktestEngineSettings
from backtest_engine_svc.data.loader import fetch_candles_range_with_fallback, fetch_funding_rates_range
from backtest_engine_svc.jobs.ops_routes import init_backtest_ops_routes
from backtest_engine_svc.jobs.ops_routes import router as backtest_ops_router
from backtest_engine_svc.jobs.service import BacktestCaps, BacktestService, resolve_git_sha
from backtest_engine_svc.jobs.worker import BacktestWorker
from platform_config import get_clock
from platform_config.database import get_session
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)

_ENGINE_VERSION = "0.1.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Service startup and shutdown.

    The legacy /backtest/* routes are pure-compute (candles arrive in the request
    body) and need no DB. The operator ops feature reads market_data + writes
    backtest.* via ``get_session``, so it requires the DB engine to be
    initialised — done through ``service_lifespan(setup_db=True)`` only when the
    feature is enabled. (No NATS: the ops path talks to the registry over HTTP.)
    """
    logger.info("service_starting", service="backtest-engine-svc")
    cfg = BacktestEngineSettings()

    if not cfg.ops_backtest_enabled:
        yield
        logger.info("service_stopping", service="backtest-engine-svc")
        return

    async with service_lifespan(app, service_name="backtest-engine-svc", settings=cfg, setup_nats=False):
        http_client = httpx.AsyncClient()

        async def load_candles(*, symbol, interval, start, end, exchange):
            async with get_session() as db:
                return await fetch_candles_range_with_fallback(
                    db, symbol=symbol, interval=interval, start=start, end=end, exchange=exchange
                )

        async def load_funding(*, symbol, start, end):
            async with get_session() as db:
                return await fetch_funding_rates_range(db, symbol=symbol, start=start, end=end)

        service = BacktestService(
            session_factory=get_session,
            http_client=http_client,
            registry_url=cfg.strategy_registry_url,
            caps=BacktestCaps(
                max_concurrent_backtests=cfg.ops_max_concurrent_backtests,
                max_backtest_range_days=cfg.ops_max_backtest_range_days,
            ),
            now_fn=lambda: get_clock().now(),
            engine_version=_ENGINE_VERSION,
            git_sha=resolve_git_sha(),
        )
        init_backtest_ops_routes(service)
        worker = BacktestWorker(
            session_factory=get_session,
            clock=get_clock(),
            load_candles=load_candles,
            load_funding=load_funding,
            max_concurrent_jobs=cfg.ops_max_concurrent_backtests,
            poll_interval_s=cfg.ops_backtest_poll_interval_s,
            lease_seconds=cfg.ops_backtest_lease_seconds,
        )
        await worker.start()
        try:
            yield
        finally:
            await worker.stop()
            await http_client.aclose()
    logger.info("service_stopping", service="backtest-engine-svc")


def create_app(
    settings: BacktestEngineSettings | None = None,
    jwt_settings: JWTSettings | None = None,
) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or BacktestEngineSettings()
    jwt = jwt_settings or JWTSettings()

    app = FastAPI(
        title="Backtest Engine Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="backtest-engine-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    from backtest_engine_svc.routes import build_router

    app.include_router(build_router(jwt_settings=jwt, auth_required=cfg.auth_required))

    # Operator backtest command API (only when the feature is enabled).
    if cfg.ops_backtest_enabled:
        app.include_router(backtest_ops_router)

    return app


app = create_app()
