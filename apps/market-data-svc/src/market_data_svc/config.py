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
    # latest event per tracked symbol, so ``market_data.funding_rates``
    # (used by paper funding settlement and the analysis pages) stays
    # current. The 5 min default keeps lag well below the 8h cadence.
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
