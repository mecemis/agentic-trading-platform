"""Market Data Service -- Ingests exchange data, normalizes, publishes to NATS."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import select

from market_data_svc.adapters.alpaca import AlpacaBarsAdapter
from market_data_svc.adapters.base import ExchangeDataAdapter
from market_data_svc.adapters.binance import BinanceKlinesAdapter
from market_data_svc.adapters.mock import MockExchangeDataAdapter
from market_data_svc.alpaca_eod import AlpacaEodFinalizer
from market_data_svc.backfill.exchange_info import ExchangeInfoClient
from market_data_svc.backfill.ops_routes import init_ops_routes
from market_data_svc.backfill.ops_routes import router as ops_backfill_router
from market_data_svc.backfill.service import BackfillCaps, BackfillService
from market_data_svc.backfill.worker import BackfillWorker
from market_data_svc.bist.client import BistClient
from market_data_svc.bist.fundamentals import BistFundamentalsIngester
from market_data_svc.bist.ingester import BistIngester
from market_data_svc.bist.routes import router as bist_router
from market_data_svc.candle_routes import router as candle_router
from market_data_svc.config import MarketDataSettings
from market_data_svc.derivatives_data_ingester import DerivativesDataIngester
from market_data_svc.equity_calendar import EquityCalendarIngester
from market_data_svc.equity_calendar.routes import router as equity_calendar_router
from market_data_svc.equity_sectors import EquityAdjustedBarHydrator, EquitySectorWorker, universe_symbols
from market_data_svc.equity_sectors.routes import router as equity_sectors_router
from market_data_svc.equity_short import EquityBarHydrator, EquityShortIngester
from market_data_svc.equity_short import derive_universe as derive_equity_universe
from market_data_svc.equity_universe import fetch_equity_universe
from market_data_svc.fundamental_metrics.routes import router as fundamentals_router
from market_data_svc.fundamental_metrics.worker import FundamentalMetricsWorker
from market_data_svc.funding_rate_ingester import FundingRateIngester
from market_data_svc.instruments_seed import seed_instruments
from market_data_svc.levels.routes import router as levels_router
from market_data_svc.liquidation_ingester import LiquidationIngester, binance_source, bybit_source
from market_data_svc.macro_attribution.routes import router as macro_attribution_router
from market_data_svc.macro_attribution.worker import MacroAttributionWorker
from market_data_svc.market_regime.routes import router as market_regime_router
from market_data_svc.market_regime.worker import MarketRegimeWorker
from market_data_svc.models import Candle
from market_data_svc.overview.routes import router as overview_router
from market_data_svc.service import MarketDataService
from market_data_svc.squeeze.equity_scorer import EquitySqueezeScorer
from market_data_svc.squeeze.model import load_model as load_squeeze_model
from market_data_svc.squeeze.outcome_worker import SqueezeOutcomeWorker
from market_data_svc.squeeze.routes import init_squeeze_routes
from market_data_svc.squeeze.routes import router as squeeze_router
from market_data_svc.squeeze.scorer import SqueezeScorer
from market_data_svc.tefas_funds import TefasClient, TefasFundIngester
from market_data_svc.tefas_funds.disclosure_ingester import FundDisclosureIngester
from market_data_svc.tefas_funds.routes import router as funds_router
from market_data_svc.us_fundamentals.ingester import UsFundamentalsIngester
from market_data_svc.us_fundamentals.routes import router as us_fundamentals_router
from market_data_svc.us_fundamentals.sec import SecClient
from market_data_svc.value_screen.routes import router as value_screen_router
from market_data_svc.value_screen.worker import ValueScreenWorker
from market_data_svc.watchlist.routes import init_watchlist_routes
from market_data_svc.watchlist.routes import router as watchlist_router
from platform_config import get_clock
from platform_config.database import get_session
from platform_config.nats_client import NatsBus, get_nats
from platform_config.service import service_lifespan
from platform_models import EQUITY_EXCHANGES
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening

logger = get_logger(__name__)

# Module-level references so routes can access the running services.
_market_data_service: MarketDataService | None = None
_alpaca_market_data_service: MarketDataService | None = None
# Loaded once at startup: absent artifact = heuristic mode, which is the
# expected state until the calibration study clears its gates.
_squeeze_model = load_squeeze_model()


def _select_adapter(settings: MarketDataSettings) -> ExchangeDataAdapter:
    """Construct the adapter named by ``settings.adapter``.

    ``binance`` — real Binance USDT-M klines via REST polling. The
    recommended path for any supervised testnet run; gives downstream
    strategies a real market regime instead of the mock random walk.

    ``mock`` — synthetic random-walk candles. Keep available for unit
    tests, CI, and local smoke; not suitable for strategy evaluation.

    See docs/runbooks/supervised-testnet-run-2-and-real-market-data.md
    for the full rationale.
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


def _build_alpaca_service(settings: MarketDataSettings, nats_bus: NatsBus) -> MarketDataService | None:
    """Construct the US-equity ingestion service, or None when not runnable.

    Runs alongside crypto ingestion as an independent MarketDataService
    (exchange='alpaca'). Deliberately fail-soft: missing keys must never
    take down crypto ingestion — the operator enables the lane by putting
    Alpaca keys in the environment (roadmap operator checkpoint 1).
    """
    if not settings.alpaca_ingestion_enabled or settings.adapter == "mock":
        return None
    if not settings.alpaca_api_key_id or not settings.alpaca_api_secret_key:
        logger.info(
            "alpaca_ingestion_skipped",
            reason="missing MARKET_DATA_ALPACA_API_KEY_ID / MARKET_DATA_ALPACA_API_SECRET_KEY",
        )
        return None

    adapter = AlpacaBarsAdapter(
        api_key_id=settings.alpaca_api_key_id,
        api_secret_key=settings.alpaca_api_secret_key,
        base_url=settings.alpaca_data_base_url,
        feed=settings.alpaca_feed,
        adjustment=settings.alpaca_adjustment,
        request_timeout_s=settings.alpaca_request_timeout_s,
        poll_interval_s=settings.alpaca_poll_interval_s,
        closed_market_poll_interval_s=settings.alpaca_closed_market_poll_interval_s,
        sip_delay_minutes=settings.alpaca_sip_delay_minutes,
        post_close_grace_minutes=settings.alpaca_post_close_grace_minutes,
        initial_lookback_days=settings.alpaca_initial_lookback_days,
    )

    async def _equity_symbol_source() -> list[str]:
        """The live equity universe: core, plus what the operator and the
        scanner have actually pointed at."""
        async with get_session() as session:
            symbols = await fetch_equity_universe(
                session,
                core=settings.alpaca_symbols,
                equity_exchanges=sorted(EQUITY_EXCHANGES),
                limit=settings.alpaca_universe_limit,
                squeeze_limit=settings.alpaca_universe_squeeze_limit,
                min_days_to_cover=settings.equity_squeeze_min_days_to_cover,
                min_avg_daily_volume=settings.equity_squeeze_min_avg_daily_volume,
                follow_watchlist=settings.alpaca_universe_follow_watchlist,
                follow_squeeze=settings.alpaca_universe_follow_squeeze,
            )
        # Keep the registry in step with what is actually being ingested, so
        # other services can read one answer to "which equities does this
        # platform carry" instead of each keeping a list.
        try:
            async with get_session() as session:
                await seed_instruments(session, equity_symbols=symbols, now=get_clock().now())
        except Exception:
            logger.exception("equity_universe_instrument_seed_failed")
        return symbols

    follows_anything = settings.alpaca_universe_follow_watchlist or settings.alpaca_universe_follow_squeeze
    return MarketDataService(
        adapter=adapter,
        nats_bus=nats_bus,
        trading_env=settings.trading_env,
        symbols=settings.alpaca_symbols,
        intervals=settings.alpaca_intervals,
        # The universe is derived, not typed in: the scanners keep surfacing
        # names, and every one of them used to land on a chart with no intraday
        # history because nobody had edited a constant.
        auto_track_enabled=follows_anything,
        symbol_refresh_interval_s=settings.alpaca_universe_refresh_s,
        symbol_source=_equity_symbol_source if follows_anything else None,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Service startup and shutdown."""
    global _market_data_service, _alpaca_market_data_service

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

        # Instrument registry seeding (equities roadmap E1.4). Idempotent
        # ON CONFLICT DO NOTHING upserts — fail-soft, never blocks
        # ingestion; runs regardless of Alpaca keys (registry is metadata).
        if settings.adapter != "mock":
            try:
                async with get_session() as session:
                    seed_counts = await seed_instruments(
                        session,
                        equity_symbols=settings.alpaca_symbols,
                        now=get_clock().now(),
                    )
                logger.info(
                    "instruments_seeded",
                    equities_inserted=seed_counts.equities_inserted,
                    crypto_adopted=seed_counts.crypto_adopted,
                )
            except Exception:
                logger.exception("instruments_seed_failed")

        # US-equity bars ingestion (equities roadmap E1) — a second
        # MarketDataService instance on the same NATS bus, publishing
        # exchange='alpaca' candles on the standard candle subjects.
        alpaca_service = _build_alpaca_service(settings, nats_bus)
        alpaca_eod: AlpacaEodFinalizer | None = None
        if alpaca_service is not None:
            _alpaca_market_data_service = alpaca_service
            await alpaca_service.start()
            logger.info(
                "alpaca_ingestion_started",
                symbols=len(settings.alpaca_symbols),
                intervals=settings.alpaca_intervals,
                feed=settings.alpaca_feed,
            )

            # EOD finalization (E1.3): official daily bar shortly after
            # every close; idempotent upsert + re-emit only on change.
            if settings.alpaca_eod_enabled:
                alpaca_eod = AlpacaEodFinalizer(
                    api_key_id=settings.alpaca_api_key_id,
                    api_secret_key=settings.alpaca_api_secret_key,
                    symbols=settings.alpaca_symbols,
                    nats_bus=nats_bus,
                    trading_env=settings.trading_env,
                    base_url=settings.alpaca_data_base_url,
                    feed=settings.alpaca_feed,
                    adjustment=settings.alpaca_adjustment,
                    finalize_delay_minutes=settings.alpaca_eod_finalize_delay_minutes,
                    check_interval_s=settings.alpaca_eod_check_interval_s,
                    request_timeout_s=settings.alpaca_request_timeout_s,
                )
                await alpaca_eod.start()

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

        # The squeeze scan's universe, derived from short interest. Defined here
        # rather than inside the squeeze block because the sector lane's bar
        # hydrator needs it too, and must not depend on the squeeze lane being
        # enabled to see it.
        async def _equity_universe() -> list[str]:
            async with get_session() as session:
                members = await derive_equity_universe(
                    session,
                    limit=settings.equity_squeeze_universe_size,
                    min_days_to_cover=settings.equity_squeeze_min_days_to_cover,
                    min_avg_daily_volume=settings.equity_squeeze_min_avg_daily_volume,
                )
            return [m.symbol for m in members]

        # US-equity squeeze scan. Three cooperating workers, each fail-soft on
        # its own: FINRA pull → derived universe → daily bars → hourly score.
        # Deliberately independent of the crypto scan — a FINRA outage must not
        # touch it, and an equity universe that is not ready yet shows as an
        # empty tab rather than as a stale one.
        equity_short_ingester: EquityShortIngester | None = None
        equity_bar_hydrator: EquityBarHydrator | None = None
        equity_squeeze_scorer: EquitySqueezeScorer | None = None
        if settings.equity_squeeze_enabled and settings.adapter != "mock":
            equity_short_ingester = EquityShortIngester(
                interval_s=settings.equity_short_ingest_interval_s,
                short_interest_lookback_days=settings.equity_short_interest_lookback_days,
                short_volume_lookback_days=settings.equity_short_volume_lookback_days,
                short_volume_retention_days=settings.equity_short_volume_retention_days,
                # Pulled a notch wider than the scan's own floors so a threshold
                # change does not require re-downloading history.
                min_days_to_cover=max(1.0, settings.equity_squeeze_min_days_to_cover - 1.0),
                min_avg_daily_volume=max(100_000, settings.equity_squeeze_min_avg_daily_volume // 2),
            )
            await equity_short_ingester.start()

            if settings.alpaca_api_key_id and settings.alpaca_api_secret_key:
                equity_bar_hydrator = EquityBarHydrator(
                    api_key_id=settings.alpaca_api_key_id,
                    api_secret_key=settings.alpaca_api_secret_key,
                    universe_source=_equity_universe,
                    base_url=settings.alpaca_data_base_url,
                    feed=settings.alpaca_feed,
                    adjustment=settings.alpaca_adjustment,
                    history_days=settings.equity_bar_history_days,
                    interval_s=settings.equity_bar_hydrate_interval_s,
                    request_timeout_s=settings.alpaca_request_timeout_s,
                    sip_delay_minutes=settings.alpaca_sip_delay_minutes,
                )
                await equity_bar_hydrator.start()
            else:
                # Said out loud: without keys the scan will run and find no
                # price history, which looks identical to "nothing qualified".
                logger.warning("equity_squeeze_bars_unavailable", reason="alpaca_keys_missing")

            equity_squeeze_scorer = EquitySqueezeScorer(
                universe_source=_equity_universe,
                interval_s=settings.equity_squeeze_scorer_interval_s,
                max_concurrency=settings.equity_squeeze_max_concurrency,
                # None when no hydrator runs (no keys) — the sweep then proceeds
                # and reports the missing history rather than waiting on a
                # signal that will never arrive.
                bars_ready=(equity_bar_hydrator.first_cycle_complete if equity_bar_hydrator is not None else None),
            )
            await equity_squeeze_scorer.start()

        # US-equity sector intelligence. Independent of the squeeze lane: its
        # own ADJUSTED price series, its own universe (every listed name above
        # the floors, not the short-interest ranking), its own daily cycle. The
        # ordering below is the one the squeeze lane had to learn twice — the
        # universe is refreshed before bars are fetched for it, and the views
        # are rendered only after the first hydration cycle.
        equity_sector_hydrator: EquityAdjustedBarHydrator | None = None
        equity_sector_worker: EquitySectorWorker | None = None
        if settings.equity_sectors_enabled and settings.adapter != "mock":
            if settings.alpaca_api_key_id and settings.alpaca_api_secret_key:
                # The adjusted series feeds BOTH equity analytics lanes, so it
                # covers both universes. The squeeze scan's names are derived
                # from short interest and are frequently below the sector
                # universe's market-cap floor — hydrating only the sector list
                # left 18 of its 100 symbols with no adjusted history at all.
                async def _analytics_universe() -> list[str]:
                    sector_names = await universe_symbols()
                    squeeze_names = await _equity_universe()
                    return list(dict.fromkeys([*sector_names, *squeeze_names]))

                equity_sector_hydrator = EquityAdjustedBarHydrator(
                    api_key_id=settings.alpaca_api_key_id,
                    api_secret_key=settings.alpaca_api_secret_key,
                    universe_source=_analytics_universe,
                    base_url=settings.alpaca_data_base_url,
                    feed=settings.alpaca_feed,
                    history_days=settings.equity_sectors_history_days,
                    interval_s=settings.equity_sectors_bar_interval_s,
                    request_timeout_s=max(60.0, settings.alpaca_request_timeout_s),
                    sip_delay_minutes=settings.alpaca_sip_delay_minutes,
                    full_refresh_interval_days=settings.equity_sectors_full_refresh_days,
                )
                await equity_sector_hydrator.start()
            else:
                logger.warning("equity_sectors_bars_unavailable", reason="alpaca_keys_missing")

            equity_sector_worker = EquitySectorWorker(
                bars_ready=(
                    equity_sector_hydrator.first_cycle_complete if equity_sector_hydrator is not None else None
                ),
                interval_s=settings.equity_sectors_interval_s,
                snapshot_retention_days=settings.equity_sectors_snapshot_retention_days,
            )
            await equity_sector_worker.start()

        # Earnings + ex-dividend agenda. Keyless and independent of the Alpaca
        # credentials, so it runs even where bar ingestion cannot.
        equity_calendar_ingester: EquityCalendarIngester | None = None
        if settings.equity_calendar_enabled and settings.adapter != "mock":
            equity_calendar_ingester = EquityCalendarIngester(
                days_back=settings.equity_calendar_days_back,
                days_forward=settings.equity_calendar_days_forward,
                interval_s=settings.equity_calendar_interval_s,
            )
            await equity_calendar_ingester.start()

        # TEFAS investment funds. Keyless, and entirely outside the trading
        # path — it feeds the Fonlar page and touches no intent, risk or venue.
        tefas_fund_ingester: TefasFundIngester | None = None
        if settings.tefas_funds_enabled and settings.adapter != "mock":
            tefas_fund_ingester = TefasFundIngester(
                client=TefasClient(
                    timeout_s=settings.tefas_funds_request_timeout_s,
                    throttle_backoff_s=settings.tefas_funds_throttle_backoff_s,
                ),
                interval_s=settings.tefas_funds_interval_s,
                backfill_years=settings.tefas_funds_backfill_years,
                backfill_enabled=settings.tefas_funds_backfill_enabled,
                month_pace_s=settings.tefas_funds_month_pace_s,
            )
            await tefas_fund_ingester.start()

        # Borsa İstanbul shares. Keyless and outside the trading path, like the
        # fund lane — it feeds a data surface and touches no intent or venue.
        bist_ingester: BistIngester | None = None
        if settings.bist_enabled and settings.adapter != "mock":
            bist_ingester = BistIngester(
                client=BistClient(
                    timeout_s=settings.bist_request_timeout_s,
                    pace_s=settings.bist_pace_s,
                ),
                interval_s=settings.bist_interval_s,
                backfill_years=settings.bist_backfill_years,
                company_refresh_days=settings.bist_company_refresh_days,
            )
            await bist_ingester.start()

        # Statements and sectors. Its own loop because the cadence is quarterly,
        # not hourly, and its own client so a slow statement walk never delays
        # the price cycle behind a shared request lock.
        bist_fundamentals: BistFundamentalsIngester | None = None
        if settings.bist_enabled and settings.bist_fundamentals_enabled and settings.adapter != "mock":
            bist_fundamentals = BistFundamentalsIngester(
                client=BistClient(
                    timeout_s=settings.bist_request_timeout_s,
                    pace_s=settings.bist_pace_s,
                ),
                interval_s=settings.bist_fundamentals_interval_s,
                sector_refresh_days=settings.bist_sector_refresh_days,
                probe_budget=settings.bist_group_probe_budget,
            )
            await bist_fundamentals.start()

        # SEC company facts for the US universe. Driven by SEC's daily filing
        # index — a company's facts change only when it files — so the cycle is
        # one index request plus one per tracked filer that actually reported.
        us_fundamentals: UsFundamentalsIngester | None = None
        if settings.us_fundamentals_enabled and settings.adapter != "mock":
            us_fundamentals = UsFundamentalsIngester(
                client=SecClient(user_agent=settings.sec_user_agent, pace_s=settings.sec_pace_s),
                interval_s=settings.us_fundamentals_interval_s,
                lookback_days=settings.us_fundamentals_lookback_days,
                company_budget=settings.us_fundamentals_company_budget,
            )
            await us_fundamentals.start()

        # The layer that makes the two raw stores comparable. Rebuilt whole on a
        # slow cycle rather than incrementally: statements move four times a
        # year, and a full pass means a change to the mapping reaches the table
        # without anyone remembering to trigger one.
        fundamental_metrics: FundamentalMetricsWorker | None = None
        if settings.fundamental_metrics_enabled and settings.adapter != "mock":
            fundamental_metrics = FundamentalMetricsWorker(
                interval_s=settings.fundamental_metrics_interval_s,
            )
            await fundamental_metrics.start()

        # The ranking itself. Daily and dated, so the store keeps a record of
        # what the screen said rather than one mutable snapshot.
        value_screen: ValueScreenWorker | None = None
        if settings.value_screen_enabled and settings.adapter != "mock":
            value_screen = ValueScreenWorker(interval_s=settings.value_screen_interval_s)
            await value_screen.start()

        # Trend, breadth and what the market pays above the risk-free rate. It
        # sizes the screen's output; it never gates the list.
        market_regime: MarketRegimeWorker | None = None
        if settings.market_regime_enabled and settings.adapter != "mock":
            market_regime = MarketRegimeWorker(
                client=BistClient(
                    timeout_s=settings.bist_request_timeout_s,
                    pace_s=settings.bist_pace_s,
                ),
                interval_s=settings.market_regime_interval_s,
            )
            await market_regime.start()

        # What each BIST share moves with. Fitted on its own price history, so
        # it runs after the ingest rather than beside it.
        macro_attribution: MacroAttributionWorker | None = None
        if settings.macro_attribution_enabled and settings.adapter != "mock":
            macro_attribution = MacroAttributionWorker(interval_s=settings.macro_attribution_interval_s)
            await macro_attribution.start()

        # SPK bulletin decisions and Turkish newswire items about funds.
        fund_disclosure_ingester: FundDisclosureIngester | None = None
        if settings.tefas_funds_enabled and settings.adapter != "mock":
            fund_disclosure_ingester = FundDisclosureIngester(
                interval_s=settings.fund_disclosures_interval_s,
                backfill_years=settings.fund_disclosures_backfill_years,
                news_enabled=settings.fund_news_enabled,
            )
            await fund_disclosure_ingester.start()

        # Operator candle-backfill dispatcher (feature-flagged). Runs queued
        # jobs from market_data.candle_backfill_jobs at bounded concurrency,
        # sharing a Binance rate budget so live ingestion keeps priority.
        backfill_worker: BackfillWorker | None = None
        if settings.backfill_enabled:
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
            init_ops_routes(backfill_service)
            backfill_worker = BackfillWorker(
                session_factory=get_session,
                clock=get_clock(),
                max_concurrent_jobs=settings.backfill_max_concurrent_jobs,
                rate_concurrency=settings.backfill_rate_concurrency,
                max_candles_per_job=settings.backfill_max_candles_per_job,
                poll_interval_s=settings.backfill_poll_interval_s,
                lease_seconds=settings.backfill_lease_seconds,
                pace_s=settings.backfill_pace_s,
                alpaca_key_id=settings.alpaca_api_key_id,
                alpaca_secret_key=settings.alpaca_api_secret_key,
                alpaca_feed=settings.alpaca_feed,
                alpaca_adjustment=settings.alpaca_adjustment,
            )
            await backfill_worker.start()

        yield

        if backfill_worker is not None:
            await backfill_worker.stop()
        if equity_sector_worker is not None:
            await equity_sector_worker.stop()
        if equity_calendar_ingester is not None:
            await equity_calendar_ingester.stop()
        if macro_attribution is not None:
            await macro_attribution.stop()
        if market_regime is not None:
            await market_regime.stop()
        if value_screen is not None:
            await value_screen.stop()
        if fundamental_metrics is not None:
            await fundamental_metrics.stop()
        if us_fundamentals is not None:
            await us_fundamentals.stop()
        if bist_fundamentals is not None:
            await bist_fundamentals.stop()
        if bist_ingester is not None:
            await bist_ingester.stop()
        if tefas_fund_ingester is not None:
            await tefas_fund_ingester.stop()
        if fund_disclosure_ingester is not None:
            await fund_disclosure_ingester.stop()
        if equity_sector_hydrator is not None:
            await equity_sector_hydrator.stop()
        if equity_squeeze_scorer is not None:
            await equity_squeeze_scorer.stop()
        if equity_bar_hydrator is not None:
            await equity_bar_hydrator.stop()
        if equity_short_ingester is not None:
            await equity_short_ingester.stop()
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
        if alpaca_eod is not None:
            await alpaca_eod.stop()
        if alpaca_service is not None:
            await alpaca_service.stop()
            _alpaca_market_data_service = None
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

    # Equity sector intelligence (observation-only, serves rendered snapshots)
    app.include_router(equity_sectors_router)

    # Earnings and ex-dividend agenda (stored, because the feed keeps no past)
    app.include_router(equity_calendar_router)

    # TEFAS investment funds (read-only; no order path touches this lane)
    app.include_router(funds_router)
    app.include_router(bist_router)
    app.include_router(us_fundamentals_router)
    app.include_router(fundamentals_router)
    app.include_router(value_screen_router)
    app.include_router(market_regime_router)
    app.include_router(macro_attribution_router)

    # Operator candle-backfill command API (only when the feature is enabled).
    if cfg.backfill_enabled:
        app.include_router(ops_backfill_router)

    @app.get("/candles/{symbol}")
    async def get_candles(
        symbol: str,
        interval: str = Query(default="1m", description="Candle interval"),
        limit: int = Query(default=100, ge=1, le=1000, description="Max candles"),
    ) -> list[dict]:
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
    async def status() -> dict:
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
        if _alpaca_market_data_service is not None:
            status_payload["alpaca_adapter"] = await _alpaca_market_data_service._adapter.get_health()
        return status_payload

    return app


app = create_app()
