"""Configuration for Market Data Service."""

from datetime import timedelta
from typing import Literal

from platform_config.settings import PlatformSettings


class MarketDataSettings(PlatformSettings):
    """Market Data Service settings."""

    model_config = {"env_prefix": "MARKET_DATA_"}

    exchanges: list[str] = ["binance"]
    symbols: list[str] = ["BTC-USDT", "ETH-USDT"]
    intervals: list[str] = ["1m", "5m", "1h"]
    ws_reconnect_delay_s: int = 5
    candle_interval_seconds: int = 2

    # --- Adapter selection ---
    # ``binance`` is the recommended path for supervised testnet runs and
    # real-data evaluation; ``mock`` stays available for unit tests, CI,
    # and dev smoke. See
    # docs/runbooks/supervised-testnet-run-2-and-real-market-data.md.
    adapter: Literal["mock", "binance"] = "binance"

    # --- Binance REST adapter ---
    # Mainnet is correct for supervised testnet: strategies see real
    # market behavior while live-execution-svc submits to the testnet
    # exchange. Both can coexist intentionally.
    binance_base_url: str | None = None  # None ⇒ pick from use_testnet
    binance_use_testnet: bool = False
    binance_request_timeout_s: float = 5.0
    binance_poll_interval_s: float = 30.0

    # --- Dynamic symbol auto-tracking ---
    # The live candle poller starts from ``symbols`` but also adopts any perp
    # pair with recently-stored candles — e.g. one the operator just backfilled
    # from the Charts view — so added pairs keep streaming without a config
    # change or restart. Pairs whose freshest 1m candle is older than
    # ``symbol_auto_track_max_age_days`` are not adopted (stale research
    # backfills stay dormant). Rechecked every ``symbol_refresh_interval_s``.
    symbol_auto_track_enabled: bool = True
    symbol_refresh_interval_s: float = 300.0
    symbol_auto_track_max_age_days: float = 7.0

    # --- Funding rate ingestion ---
    # Continuous polling of Binance ``/fapi/v1/fundingRate`` for the
    # latest event per tracked symbol. The funding-arb strategy family
    # needs ``market_data.funding_rates`` to stay current with live
    # events (every 8h on Binance USDT-M). 5min default keeps DB lag
    # well below the 8h decision cadence.
    funding_rate_ingestion_enabled: bool = True
    funding_rate_poll_interval_s: float = 300.0
    funding_rate_symbols: list[str] = [
        "BTC-USDT",
        "ETH-USDT",
        "SOL-USDT",
        "BNB-USDT",
        "DOGE-USDT",
        "AVAX-USDT",
        "ADA-USDT",
    ]

    # --- Funding rate catch-up replay ---
    # On startup, if the DB's last funding_time for a symbol is older
    # than ``funding_catch_up_lag_threshold_hours``, the ingester
    # backfills missed events from Binance before entering the steady-
    # state poll loop. This prevents silent data gaps after a service
    # restart following an outage (RCA: 2026-05-19 gap investigation).
    #
    # funding_catch_up_lag_threshold_hours (default 16h):
    #   2× the Binance funding interval (8h). A lag > 16h means at least
    #   one funding event was missed.
    #
    # funding_catch_up_max_fetch_days (default 30d):
    #   Safety cap. Even if the lag is 90 days, only the most recent
    #   30 days are fetched. A 90-day outage is not a routine restart —
    #   operator should handle that case manually with the backfill script.
    #
    # funding_catch_up_enabled (default True):
    #   Master switch. Set to False to disable catch-up replay entirely,
    #   e.g., in environments where the DB is pre-populated by a separate
    #   backfill process.
    funding_catch_up_lag_threshold_hours: float = 16.0
    funding_catch_up_max_fetch_days: float = 30.0
    funding_catch_up_enabled: bool = True

    # --- Derivatives data ingestion (open interest + taker-flow/CVD) ---
    # Continuous polling of Binance ``/futures/data/openInterestHist`` (5-min OI)
    # and ``/fapi/v1/klines`` (taker-buy volume → CVD), UPSERTing
    # ``market_data.derivatives_metrics`` + ``market_data.kline_taker_flow``.
    # These tables had no live updater (only one-shot backfills) and went stale.
    # 5-min default = OI's native bucket cadence; faster polling returns identical
    # data. Each cycle fetches the last N points so small gaps self-heal.
    derivatives_data_ingestion_enabled: bool = True
    derivatives_data_poll_interval_s: float = 300.0
    derivatives_data_symbols: list[str] = [
        "BTC-USDT",
        "ETH-USDT",
        "SOL-USDT",
        "BNB-USDT",
        "DOGE-USDT",
        "AVAX-USDT",
        "ADA-USDT",
        "XRP-USDT",
    ]

    # Two-tier universe (Squeeze Radar, 2026-08). The list above is the CORE
    # tier: polled every cycle, because the capital path depends on its
    # freshness. The EXTENDED tier is the liquidity-ranked top-N perps, refreshed
    # daily from the venue and polled on a slower multiple — squeezes happen in
    # mid-caps, so a scanner restricted to the majors finds nothing, but polling
    # 120 symbols at core cadence would blow the budget.
    #
    # Rate budget: the ``/futures/data/*`` family is capped at 1000 requests per
    # 5 minutes per IP and this ingester issues 5 of them per symbol. At 120
    # symbols on every 3rd 5-min cycle that is ~600 requests per 15 minutes —
    # comfortably inside the cap with the core tier's traffic on top.
    #
    # derivatives_positioning_enabled (default True):
    #   Polls the four long/short + taker ratio endpoints and merges them into
    #   the same rows as OI. Before 2026-08 these columns were NULL for live
    #   rows and only the Vision backfill carried them, so every positioning
    #   feature went blind at the backfill edge. Set False to fall back to
    #   OI-only ingestion (1 request per symbol instead of 5).
    derivatives_universe_enabled: bool = True
    derivatives_universe_limit: int = 120
    derivatives_universe_refresh_interval_s: float = 86_400.0
    derivatives_extended_every_n_cycles: int = 3
    derivatives_max_concurrency: int = 5
    derivatives_positioning_enabled: bool = True
    # derivatives_persist_candles (default True):
    #   Also write the OHLCV half of the taker-flow kline response into
    #   market_data.candles. Zero extra API calls — the same request already
    #   returns it and it was being discarded. This is what makes the wide scan
    #   universe scoreable: the live candle poller tracks only ~10 symbols, so
    #   without it the other ~113 would have open interest and positioning but
    #   no price history, and the squeeze scorer would skip them forever.
    #   Does NOT publish candle.closed events — the live poller owns that path
    #   and the signal chain is sized for its symbol set.
    derivatives_persist_candles: bool = True

    # --- Liquidation ingestion (Squeeze Radar "fuel" evidence) ---
    # Streams realised forced closures into ``market_data.liquidations``.
    #
    # liquidation_venue (default "bybit"):
    #   ``bybit``   — ``allLiquidation.{symbol}`` publishes EVERY liquidation
    #                 (the topic exists specifically to lift the old
    #                 one-per-symbol-per-second cap), so notional is a true
    #                 count. Per-symbol subscribe, so the universe size shows up
    #                 as a subscription list.
    #   ``binance`` — ``!forceOrder@arr`` is venue-wide on one connection (much
    #                 cheaper) but throttled to one message per symbol per
    #                 second, so it UNDERCOUNTS during cascades. It is also
    #                 unreachable from the current production node: the
    #                 fstream.binance.com WS edge completes the handshake and
    #                 then delivers nothing (verified 2026-08-07 against a
    #                 btcusdt@aggTrade control, while Binance spot WS and Bybit
    #                 WS streamed normally from the same host).
    #   Default is bybit on both counts: it is reachable AND higher fidelity.
    #   Rows are NOT interchangeable across venues — every consumer must filter
    #   ``exchange`` (same discipline kline_taker_flow already requires).
    #
    # liquidation_symbols:
    #   Fallback subscription list for per-symbol venues (ignored by Binance,
    #   which is venue-wide). Normally UNUSED: the ingester follows the
    #   derivatives ingester's live universe (core + liquidity-ranked top-N) and
    #   resubscribes when it changes, because liquidations on the 8 majors alone
    #   are rare enough that the feed reads empty for hours. This list only
    #   applies when the derivatives ingester is disabled.
    #
    # liquidation_flush_interval_s (default 5s):
    #   Latency/throughput trade-off. The consumer aggregates to 1h buckets, so
    #   seconds of write lag are immaterial; batching is what matters.
    #
    # liquidation_max_buffer (default 5000):
    #   Backpressure ceiling. Beyond this, newest events are shed and counted —
    #   a saturated feed must be visible in the logs, because silent loss looks
    #   exactly like a quiet market.
    #
    # liquidation_silence_alert_s (default 900s):
    #   Zero FRAMES (not zero rows) for this long means the socket is open but
    #   dead. Logged at error level so the silent-staleness trap is loud.
    #
    # NOTE: per the pre-registration brief
    # (docs/research/2026-08-07-squeeze-radar-h0-brief.md §5.2) realised
    # liquidations are corroborating evidence only — never a calibrated feature.
    liquidation_ingestion_enabled: bool = True
    liquidation_venue: str = "bybit"
    liquidation_symbols: list[str] = []
    liquidation_flush_interval_s: float = 5.0
    liquidation_max_buffer: int = 5_000
    liquidation_reconnect_delay_s: float = 5.0
    liquidation_silence_alert_s: float = 900.0

    @property
    def effective_liquidation_symbols(self) -> list[str]:
        """Subscription universe, defaulting to the derivatives symbols."""
        return self.liquidation_symbols or self.derivatives_data_symbols

    # --- Squeeze Radar (observation-only scanner) ---
    # Hourly sweep scoring the tracked perp universe into
    # market_data.squeeze_scores. Persisting rather than computing per request
    # is partly latency, but mostly so the forecast is on the record and can be
    # scored later — see docs/research/2026-08-07-squeeze-radar-h0-brief.md §8.
    #
    # NOT on the capital path. This must never be read by sizing, risk,
    # strategy-decision, allocation, hedging, chart bots or backtests (brief §7).
    #
    # squeeze_scorer_interval_s (default 1h):
    #   Matches the 1h decision bar the features are computed on. Faster would
    #   re-score identical inputs.
    #
    # squeeze_outcome_worker_enabled (default True):
    #   Labels matured snapshots and scores them with a Brier score. This is the
    #   only thing that can detect calibration drift in production — the offline
    #   walk-forward study ends the day it is run. Turning it off makes the
    #   probability unfalsifiable, so leave it on.
    squeeze_enabled: bool = True
    squeeze_scorer_interval_s: float = 3600.0
    squeeze_max_concurrency: int = 4
    squeeze_outcome_worker_enabled: bool = True
    squeeze_outcome_interval_s: float = 3600.0

    # --- US-equity sector intelligence (Narrative Intel equity page) ---
    # A second equity lane, unrelated to the squeeze scan: sector/theme rotation
    # from ADJUSTED ETF history plus company standing measured against each
    # name's own sector. It keeps its own price series
    # (market_data.equity_daily_adjusted) because market_data.candles is raw by
    # contract for the trading path, and a raw series is unusable for
    # multi-month comparison — XLK's trailing year reads -26% raw and +48%
    # adjusted. Needs the same Alpaca keys as the rest of the equity lane;
    # without them the universe still refreshes but no bars arrive and the page
    # reports the empty state.
    equity_sectors_enabled: bool = True
    equity_sectors_interval_s: float = 21_600.0
    equity_sectors_bar_interval_s: float = 21_600.0
    # 900 days, not 500, because the SQUEEZE lane reads this series too and asks
    # for 900 (``EQUITY_LOOKBACK_DAYS``): its conditional move size is measured
    # over that window, and a shorter one silently shrinks the sample the
    # measurement rests on. The sector board only reads the trailing 400, so the
    # extra history costs storage and nothing else. Keep the two in step.
    equity_sectors_history_days: int = 900
    equity_sectors_snapshot_retention_days: float = 30.0
    equity_sectors_full_refresh_days: float = 7.0

    # --- US-equity squeeze scan (FINRA short-side feeds) ---
    # A second squeeze scan over US equities, written into the same
    # squeeze_scores table under exchange='alpaca'. Three cooperating pieces:
    #   1. the FINRA ingester (semi-monthly short interest + daily Reg SHO
    #      short volume, both free and unauthenticated),
    #   2. a universe DERIVED from that short interest — the configured
    #      29-symbol live universe is mega-caps whose short interest is ~1% of
    #      float, so a squeeze scan over it would read "quiet" forever,
    #   3. daily-bar hydration for the derived names (needs the same Alpaca
    #      keys as live equity ingestion; without them the scan has short
    #      interest and no price history to measure a move against).
    # The floors keep out two different kinds of noise: a position that clears
    # in an afternoon cannot be squeezed, and a high days-to-cover on a name
    # that barely trades is a liquidity fact rather than a setup.
    # --- Earnings + ex-dividend agenda ---------------------------------------
    #: Keyless (Nasdaq's public calendars), so this runs independently of the
    #: Alpaca credentials the bar lanes need.
    equity_calendar_enabled: bool = True
    #: The window reaches BACKWARD too: Nasdaq drops a date once it has passed,
    #: so a report day not captured while upcoming is gone for good — and with
    #: it the ability to ask later what the stock did on it.
    equity_calendar_days_back: int = 10
    #: Three weeks out is well populated; five is nearly empty. Asking further
    #: costs requests and returns nothing.
    equity_calendar_days_forward: int = 28
    equity_calendar_interval_s: float = 21_600.0

    # --- TEFAS investment funds (Fonlar lane) --------------------------------
    #: Keyless, like the equity calendars: the TEFAS endpoints need no
    #: credentials. The site's pages sit behind a bot challenge but the API does
    #: not, so plain HTTP is the whole dependency.
    tefas_funds_enabled: bool = True
    tefas_funds_interval_s: float = 21_600.0
    #: A five-year walk is sixty requests of about 10 MB each. It runs once,
    #: skips months already settled, and stops when the feed's rolling horizon
    #: starts answering empty.
    tefas_funds_backfill_enabled: bool = True
    tefas_funds_backfill_years: int = 5
    #: Seconds between monthly calls. The feed answers ERR-224 under sustained
    #: load and sends no Retry-After, so the pace is ours to set.
    tefas_funds_month_pace_s: float = 5.0
    tefas_funds_request_timeout_s: float = 180.0
    #: Observed to clear a throttle; there is no header telling us better.
    tefas_funds_throttle_backoff_s: float = 60.0
    #: SPK publishes one bulletin a week and never revises it, so a processed
    #: one is never re-read. Two years of index pages is the backfill.
    fund_disclosures_interval_s: float = 21_600.0
    fund_disclosures_backfill_years: int = 2
    #: Newswire polling. The feeds keep no history, so a missed poll is a
    #: permanently missed item.
    fund_news_enabled: bool = True

    # --- Borsa İstanbul equities (BIST lane) ---------------------------------
    #: Keyless. Prices come from İş Yatırım's own two page endpoints (a Referer
    #: header is the whole auth) and identity from KAP's company page. Yahoo
    #: Finance was measured and refuses this network outright.
    bist_enabled: bool = True
    #: Hourly. BIST closes at 18:10 local; a cycle inside the session writes
    #: only completed sessions anyway, because closes come from the history
    #: endpoint rather than the live quote.
    bist_interval_s: float = 3600.0
    bist_backfill_years: int = 5
    #: One call per ticker, ~800 tickers. The pace is ours to set: neither
    #: source publishes a rate limit, and neither should be found out the hard
    #: way the way TEFAS was.
    bist_pace_s: float = 0.25
    bist_request_timeout_s: float = 20.0
    #: KAP's list changes on the scale of months and costs 1.5 MB to read.
    bist_company_refresh_days: int = 7

    #: Company statements and sectors. Separate from the price cadence: a
    #: balance sheet moves four times a year, so a six-hour cycle is already
    #: generous, and the deep history is a one-shot script rather than a loop.
    bist_fundamentals_enabled: bool = True
    bist_fundamentals_interval_s: float = 21_600.0
    #: KAP reorganises its sector tree on the scale of years.
    bist_sector_refresh_days: int = 30
    #: Companies whose statement group is established per cycle. The group is
    #: not published anywhere, so it costs up to three requests a head to find.
    bist_group_probe_budget: int = 40

    # --- US company fundamentals (SEC XBRL) ----------------------------------
    #: Keyless. SEC's fair-access policy asks for an identifying User-Agent with
    #: a contact address and blocks clients that look anonymous — so this is a
    #: courtesy requirement, not a credential, and belongs in config rather than
    #: in a secret store.
    us_fundamentals_enabled: bool = True
    sec_user_agent: str = ""  # SEC wants "<name> <contact email>"; set MARKET_DATA_SEC_USER_AGENT
    #: SEC's published ceiling is 10 requests a second; half of it is plenty.
    sec_pace_s: float = 0.2
    us_fundamentals_interval_s: float = 21_600.0
    #: Days of filing index re-read each cycle — covers a long weekend plus one
    #: failed cycle without making the walk expensive.
    us_fundamentals_lookback_days: int = 5
    us_fundamentals_company_budget: int = 250

    #: The derived, comparable layer over both statement stores. Twice a day is
    #: already far more often than a balance sheet changes; the cadence is about
    #: picking up a mapping change quickly, not about freshness of the data.
    fundamental_metrics_enabled: bool = True
    fundamental_metrics_interval_s: float = 43_200.0

    #: The cross-sectional ranking. Daily: prices move every session, and the
    #: dated rows are the record V6 will score forecasts against.
    value_screen_enabled: bool = True
    value_screen_interval_s: float = 86_400.0

    #: Trend, breadth and the equity risk premium. Runs after the screen, whose
    #: output supplies two of its three inputs.
    market_regime_enabled: bool = True
    market_regime_interval_s: float = 86_400.0

    #: What each BIST share moves WITH, so a price move can be attributed to the
    #: index, oil or the lira instead of guessed at. Daily, after the price
    #: ingest — it fits on closes through today.
    macro_attribution_enabled: bool = True
    macro_attribution_interval_s: float = 86_400.0

    equity_squeeze_enabled: bool = True
    equity_short_ingest_interval_s: float = 21_600.0
    equity_short_interest_lookback_days: int = 45
    equity_short_volume_lookback_days: int = 60
    equity_short_volume_retention_days: int = 400
    equity_squeeze_universe_size: int = 100
    equity_squeeze_min_days_to_cover: float = 3.0
    equity_squeeze_min_avg_daily_volume: int = 500_000
    equity_squeeze_scorer_interval_s: float = 3_600.0
    equity_squeeze_max_concurrency: int = 4
    equity_bar_hydrate_interval_s: float = 3_600.0
    equity_bar_history_days: int = 900

    # --- Alpaca US-equity bars ingestion (equities roadmap E1) ---
    # Free-tier SIP historical bars, delayed-by-design: the poll window
    # always ends at now − ``alpaca_sip_delay_minutes`` and only completed
    # bars are published. Runs alongside crypto ingestion as a second
    # MarketDataService instance with exchange='alpaca'. Enabled by
    # default but inert until BOTH keys are present in the environment
    # (MARKET_DATA_ALPACA_API_KEY_ID / MARKET_DATA_ALPACA_API_SECRET_KEY)
    # — operator checkpoint 1: add keys on the Mac mini, restart, done.
    # Universe v1 = roadmap E1.4 seed list minus BRK.B (dotted tickers
    # break NATS candle-subject tokenization; see adapters/alpaca.py).
    alpaca_ingestion_enabled: bool = True
    alpaca_api_key_id: str = ""
    alpaca_api_secret_key: str = ""
    alpaca_data_base_url: str = "https://data.alpaca.markets"
    alpaca_feed: str = "sip"
    alpaca_adjustment: str = "raw"
    #: Core equity names — a FLOOR for the live universe, not the whole of it.
    #: These anchor the sector comparisons and the session checks, so they are
    #: never evicted. Everything beyond them is derived at runtime from what the
    #: operator watches and what the scanner ranks (see ``equity_universe.py``);
    #: growing coverage should not require editing this list.
    alpaca_symbols: list[str] = [
        "AAPL",
        "MSFT",
        "NVDA",
        "AMZN",
        "GOOGL",
        "META",
        "TSLA",
        "AVGO",
        "ORCL",
        "JPM",
        "V",
        "UNH",
        "XOM",
        "LLY",
        "MA",
        "HD",
        "PG",
        "COST",
        "JNJ",
        "ABBV",
        "CRM",
        "MRK",
        "BAC",
        "NFLX",
        "AMD",
        "KO",
        "PEP",
        "WMT",
        "DIS",
    ]
    alpaca_intervals: list[str] = ["1d", "1h"]
    #: Ceiling on the derived live universe. Alpaca's bar endpoint is batched
    #: (``symbols=A,B,C``), so width costs pagination rather than requests — but
    #: an unbounded universe still turns a 90s poll into a crawl.
    alpaca_universe_limit: int = 150
    alpaca_universe_refresh_s: float = 900.0
    alpaca_universe_follow_watchlist: bool = True
    alpaca_universe_follow_squeeze: bool = True
    #: How many scanner names may enter, before the overall cap applies.
    alpaca_universe_squeeze_limit: int = 60
    alpaca_poll_interval_s: float = 90.0
    alpaca_closed_market_poll_interval_s: float = 300.0
    alpaca_sip_delay_minutes: float = 16.0
    alpaca_post_close_grace_minutes: float = 30.0
    #: How far back a symbol with no stored cursor starts. It is the history a
    #: newly adopted name arrives with, and five days of it made a chart that
    #: was technically populated and practically unreadable. A month is enough
    #: to see the setup the scanner is pointing at; anything deeper is an
    #: explicit backfill, which the markets page can now request per symbol.
    alpaca_initial_lookback_days: float = 30.0
    alpaca_request_timeout_s: float = 10.0

    # --- Alpaca EOD finalization (equities roadmap E1.3) ---
    # Shortly after every session close (calendar-aware, early closes
    # included) re-fetch the OFFICIAL daily bar, upsert it, and re-emit
    # market.candle.closed only for bars that were missing or changed —
    # the poller's grace-tail snapshot can still be revised by late
    # prints/corrections. Idempotent: matching bars produce no writes
    # and no events. Runs only when Alpaca ingestion runs (same keys).
    alpaca_eod_enabled: bool = True
    alpaca_eod_finalize_delay_minutes: float = 20.0
    alpaca_eod_check_interval_s: float = 300.0

    # --- Operator candle backfill (feature-flagged; default OFF in prod) ---
    # The dispatcher only runs when enabled. Server-side caps bound every job so
    # a browser can never trigger an unbounded Binance download. Live ingestion
    # always takes priority via the shared rate semaphore + inter-call pacing.
    backfill_enabled: bool = False
    backfill_max_candles_per_job: int = 2_000_000
    backfill_max_history_days: int = 3650
    backfill_max_concurrent_jobs: int = 3
    backfill_max_jobs_per_requester: int = 2
    backfill_rate_concurrency: int = 2
    backfill_poll_interval_s: float = 2.0
    backfill_lease_seconds: float = 120.0
    backfill_pace_s: float = 0.25

    # --- Watchlist (observation-only dashboard tooling) ---
    # Entry prices and refreshes read the stored candle hypertable only —
    # no exchange calls, no events. Tracking is pinned to ONE fine interval
    # so extremes are exact "since added" (coarser candles would smear
    # pre-add price action into the first window). Pairs without fresh
    # candles at that interval are rejected at add time.
    watchlist_track_interval: str = "1m"
    watchlist_max_price_age_hours: float = 24.0
    watchlist_max_entries: int = 200

    @property
    def watchlist_max_price_age(self) -> timedelta:
        return timedelta(hours=self.watchlist_max_price_age_hours)

    # --- Hardening ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True
