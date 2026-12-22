"""Market Data Service -- Ingests exchange data, normalizes, publishes to NATS."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import select

from market_data_svc.adapters.base import ExchangeDataAdapter
from market_data_svc.adapters.binance import BinanceKlinesAdapter
from market_data_svc.adapters.mock import MockExchangeDataAdapter
from market_data_svc.backfill.exchange_info import ExchangeInfoClient
from market_data_svc.backfill.ops_routes import init_ops_routes
from market_data_svc.backfill.ops_routes import router as ops_backfill_router
from market_data_svc.backfill.service import BackfillCaps, BackfillService
from market_data_svc.backfill.worker import BackfillWorker
from market_data_svc.candle_routes import router as candle_router
from market_data_svc.config import MarketDataSettings
from market_data_svc.derivatives_data_ingester import DerivativesDataIngester
from market_data_svc.funding_rate_ingester import FundingRateIngester
from market_data_svc.levels.routes import router as levels_router
from market_data_svc.liquidation_ingester import LiquidationIngester, binance_source, bybit_source
from market_data_svc.models import Candle
from market_data_svc.overview.routes import router as overview_router
from market_data_svc.service import MarketDataService
from market_data_svc.squeeze.model import load_model as load_squeeze_model
from market_data_svc.squeeze.outcome_worker import SqueezeOutcomeWorker
from market_data_svc.squeeze.routes import init_squeeze_routes
from market_data_svc.squeeze.routes import router as squeeze_router
from market_data_svc.squeeze.scorer import SqueezeScorer
from market_data_svc.watchlist.routes import init_watchlist_routes
from market_data_svc.watchlist.routes import router as watchlist_router
from platform_config import get_clock
from platform_config.database import get_session
from platform_config.nats_client import get_nats
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)

# Module-level references so routes can access the running services.
_market_data_service: MarketDataService | None = None
# Loaded once at startup: absent artifact = heuristic mode, which is the
# expected state until the calibration study clears its gates.
_squeeze_model = load_squeeze_model()


def _select_adapter(settings: MarketDataSettings) -> ExchangeDataAdapter:
    """Construct the adapter named by ``settings.adapter``.

    ``binance`` — real Binance USDT-M klines via REST polling. Gives
    downstream strategies a real market instead of the mock random walk.

    ``mock`` — synthetic random-walk candles. Keep available for unit
    tests, CI, and local smoke; not suitable for strategy evaluation.
    """
    if settings.adapter == "binance":
        return BinanceKlinesAdapter(
            base_url=settings.binance_base_url,
            use_testnet=settings.binance_use_testnet,
            request_timeout_s=settings.binance_request_timeout_s,
            poll_interval_s=settings.binance_poll_interval_s,
        )
    if settings.adapter == "mock":
        return MockExchangeDataAdapter(
            exchange="mock",
            candle_interval_seconds=settings.candle_interval_seconds,
        )
    raise ValueError(f"unknown market-data adapter: {settings.adapter!r}")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Service startup and shutdown."""
    global _market_data_service

    settings = MarketDataSettings()

    async with service_lifespan(
        app,
        service_name="market-data-svc",
        settings=settings,
    ):
        adapter = _select_adapter(settings)
        logger.info(
            "market_data_adapter_selected",
            adapter=settings.adapter,
            binance_use_testnet=settings.binance_use_testnet,
        )

        nats_bus = get_nats()
        service = MarketDataService(
            adapter=adapter,
            nats_bus=nats_bus,
            trading_env=settings.trading_env,
            symbols=settings.symbols,
            intervals=settings.intervals,
            auto_track_enabled=settings.symbol_auto_track_enabled and settings.adapter != "mock",
            symbol_refresh_interval_s=settings.symbol_refresh_interval_s,
            auto_track_max_age_days=settings.symbol_auto_track_max_age_days,
        )

        _market_data_service = service
        await service.start()

        # Funding-rate ingester runs alongside the candle stream. It's
        # cheap (1 HTTP call per symbol every poll_interval_s) and
        # idempotent (UNIQUE on exchange,symbol,funding_time). Skipped
        # when the mock adapter is selected — the mock has no real
        # funding-rate counterpart, and unit tests would hit Binance.
        # Funding rates always come from MAINNET fapi: testnet funding
        # is synthetic and would corrupt the strategy signal.
        # Late-bound so funding can follow the derivatives universe even though
        # it is constructed first: funding is the carry-cost half of the squeeze
        # evidence, and a static list left every mid-cap read reporting
        # "cost: feed unavailable".
        derivatives_holder: dict[str, DerivativesDataIngester] = {}

        funding_ingester: FundingRateIngester | None = None
        if settings.funding_rate_ingestion_enabled and settings.adapter == "binance":
            funding_ingester = FundingRateIngester(
                symbols=settings.funding_rate_symbols,
                symbol_source=lambda: d.tracked_symbols if (d := derivatives_holder.get("d")) is not None else [],
                exchange="binance",
                binance_base_url="https://fapi.binance.com",
                poll_interval_s=settings.funding_rate_poll_interval_s,
                request_timeout_s=settings.binance_request_timeout_s,
                catch_up_lag_threshold_hours=settings.funding_catch_up_lag_threshold_hours,
                catch_up_max_fetch_days=settings.funding_catch_up_max_fetch_days,
                catch_up_enabled=settings.funding_catch_up_enabled,
            )
            await funding_ingester.start()

        # Derivatives-data ingester (open interest + taker-flow/CVD). Same
        # always-up pattern as funding; keeps market_data.derivatives_metrics +
        # kline_taker_flow current (they previously had only one-shot backfills
        # and went stale). Binance adapter only — uses mainnet futures-data + fapi.
        derivatives_ingester: DerivativesDataIngester | None = None
        if settings.derivatives_data_ingestion_enabled and settings.adapter == "binance":
            derivatives_ingester = DerivativesDataIngester(
                symbols=settings.derivatives_data_symbols,
                exchange="binance",
                binance_base_url="https://fapi.binance.com",
                poll_interval_s=settings.derivatives_data_poll_interval_s,
                request_timeout_s=settings.binance_request_timeout_s,
                universe_enabled=settings.derivatives_universe_enabled,
                universe_limit=settings.derivatives_universe_limit,
                universe_refresh_interval_s=settings.derivatives_universe_refresh_interval_s,
                extended_every_n_cycles=settings.derivatives_extended_every_n_cycles,
                max_concurrency=settings.derivatives_max_concurrency,
                positioning_enabled=settings.derivatives_positioning_enabled,
                persist_candles=settings.derivatives_persist_candles,
            )
            await derivatives_ingester.start()
            derivatives_holder["d"] = derivatives_ingester

        # Liquidation stream (Squeeze Radar "fuel" evidence). Venue is
        # configurable because Binance's futures WS edge is unreachable from
        # the production node and undercounts even where it works — see the
        # liquidation_venue comment in config.py. Skipped under the mock
        # adapter: there is no liquidation counterpart, and unit tests must not
        # open a socket to a real exchange.
        liquidation_ingester: LiquidationIngester | None = None
        if settings.liquidation_ingestion_enabled and settings.adapter == "binance":
            # Follow the derivatives ingester's universe rather than the
            # 8-symbol core: liquidations on the majors alone are rare enough
            # that the feed reads empty for hours, which starves the fuel
            # evidence for the other ~112 scanned symbols AND trains the
            # freshness watchdog to cry wolf.
            liquidation_symbols = (
                (lambda: derivatives_ingester.tracked_symbols)
                if derivatives_ingester is not None
                else (lambda: settings.effective_liquidation_symbols)
            )
            liquidation_source = (
                binance_source() if settings.liquidation_venue == "binance" else bybit_source(liquidation_symbols)
            )
            liquidation_ingester = LiquidationIngester(
                source=liquidation_source,
                flush_interval_s=settings.liquidation_flush_interval_s,
                max_buffer=settings.liquidation_max_buffer,
                reconnect_delay_s=settings.liquidation_reconnect_delay_s,
                silence_alert_s=settings.liquidation_silence_alert_s,
            )
            await liquidation_ingester.start()

        # Squeeze Radar sweep (observation-only). Scores the derivatives
        # ingester's tracked universe so the ranked table and the calibration
        # record share one symbol set — a separate universe here would silently
        # score symbols whose OI/positioning feeds are not being kept fresh.
        squeeze_scorer: SqueezeScorer | None = None
        if settings.squeeze_enabled and derivatives_ingester is not None:
            tracked = derivatives_ingester
            squeeze_scorer = SqueezeScorer(
                symbol_source=lambda: tracked.tracked_symbols,
                exchange="binance",
                liquidation_exchange=settings.liquidation_venue,
                interval_s=settings.squeeze_scorer_interval_s,
                model=_squeeze_model,
                max_concurrency=settings.squeeze_max_concurrency,
                universe_ready=lambda: tracked.universe_ready,
            )
            await squeeze_scorer.start()

        # Grades the scorer's own forecasts once their horizon closes. Without
        # this the probability is unfalsifiable in production: the offline study
        # stops the day it runs, and drift after that is invisible.
        squeeze_outcomes: SqueezeOutcomeWorker | None = None
        if settings.squeeze_enabled and settings.squeeze_outcome_worker_enabled:
            squeeze_outcomes = SqueezeOutcomeWorker(interval_s=settings.squeeze_outcome_interval_s)
            await squeeze_outcomes.start()

        # Operator candle-backfill dispatcher (feature-flagged). Runs queued
        # jobs from market_data.candle_backfill_jobs at bounded concurrency,
        # sharing a Binance rate budget so live ingestion keeps priority.
        # The service (planning, coverage) is always wired so the backtest page
        # can check its data; only the worker that downloads is behind the flag.
        backfill_worker: BackfillWorker | None = None
        backfill_service = BackfillService(
            session_factory=get_session,
            exchange_info_client=ExchangeInfoClient(request_timeout_s=settings.binance_request_timeout_s),
            caps=BackfillCaps(
                max_candles_per_job=settings.backfill_max_candles_per_job,
                max_history_days=settings.backfill_max_history_days,
                max_concurrent_jobs=settings.backfill_max_concurrent_jobs,
                max_jobs_per_requester=settings.backfill_max_jobs_per_requester,
            ),
            now_fn=lambda: get_clock().now(),
        )
        init_ops_routes(backfill_service, backfill_enabled=settings.backfill_enabled)
        if settings.backfill_enabled:
            backfill_worker = BackfillWorker(
                session_factory=get_session,
                clock=get_clock(),
                max_concurrent_jobs=settings.backfill_max_concurrent_jobs,
                rate_concurrency=settings.backfill_rate_concurrency,
                max_candles_per_job=settings.backfill_max_candles_per_job,
                poll_interval_s=settings.backfill_poll_interval_s,
                lease_seconds=settings.backfill_lease_seconds,
                pace_s=settings.backfill_pace_s,
            )
            await backfill_worker.start()

        yield

        if backfill_worker is not None:
            await backfill_worker.stop()
        if squeeze_outcomes is not None:
            await squeeze_outcomes.stop()
        if squeeze_scorer is not None:
            await squeeze_scorer.stop()
        if liquidation_ingester is not None:
            await liquidation_ingester.stop()
        if derivatives_ingester is not None:
            await derivatives_ingester.stop()
        if funding_ingester is not None:
            await funding_ingester.stop()
        await service.stop()
        _market_data_service = None


def create_app(settings: MarketDataSettings | None = None) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or MarketDataSettings()

    app = FastAPI(
        title="Market Data Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name="market-data-svc",
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    # Versioned chart API (bounded range/cursor queries for the dashboard)
    app.include_router(candle_router)

    # Watchlist API (observation-only; reads the same stored candles)
    init_watchlist_routes(cfg)
    app.include_router(watchlist_router)

    # Levels API (observation-only S/R, zones, pivots, bias for charts)
    app.include_router(levels_router)

    # Market Pulse overview (Fear & Greed, funding, breadth, movers, BTC gauges)
    app.include_router(overview_router)
    init_squeeze_routes(cfg, model=_squeeze_model)
    app.include_router(squeeze_router)

    # Operator candle-backfill command API. Coverage and dry-run plans always
    # answer; creating a job needs MARKET_DATA_BACKFILL_ENABLED (see ops_routes).
    app.include_router(ops_backfill_router)

    @app.get("/candles/{symbol}")
    async def get_candles(
        symbol: str,
        interval: str = Query(default="1m", description="Candle interval"),
        limit: int = Query(default=100, ge=1, le=1000, description="Max candles"),
    ) -> list[dict[str, Any]]:
        """Query recent candles for a symbol from the database."""
        try:
            async with get_session() as session:
                stmt = (
                    select(Candle)
                    .where(Candle.symbol == symbol, Candle.interval == interval)
                    .order_by(Candle.open_time.desc())
                    .limit(limit)
                )
                result = await session.execute(stmt)
                candles = result.scalars().all()

                return [
                    {
                        "symbol": c.symbol,
                        "interval": c.interval,
                        "exchange": c.exchange,
                        "open_time": c.open_time.isoformat(),
                        "close_time": c.close_time.isoformat(),
                        "open": str(c.open),
                        "high": str(c.high),
                        "low": str(c.low),
                        "close": str(c.close),
                        "volume": str(c.volume),
                        "quote_volume": str(c.quote_volume),
                        "trade_count": c.trade_count,
                    }
                    for c in candles
                ]
        except RuntimeError as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Database unavailable: {exc}",
            ) from exc

    @app.get("/status")
    async def status() -> dict[str, Any]:
        """Return adapter health and service status."""
        if _market_data_service is None:
            return {
                "service": "market-data-svc",
                "status": "not_running",
                "adapter": None,
            }

        adapter_health = await _market_data_service._adapter.get_health()
        status_payload = {
            "service": "market-data-svc",
            "status": "running",
            "adapter": adapter_health,
        }
        return status_payload

    return app


app = create_app()
