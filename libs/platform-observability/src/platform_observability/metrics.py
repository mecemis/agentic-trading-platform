"""Prometheus metrics setup and pre-defined trading metric factories."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram, start_http_server


def setup_metrics(service_name: str, port: int = 9090) -> None:
    """Start Prometheus metrics HTTP server.

    Args:
        service_name: Name of the service (used as a label prefix).
        port: Port for the /metrics endpoint.
    """
    start_http_server(port)


# ---------------------------------------------------------------------------
# Pre-defined trading metrics
# Services import and use these directly; labels are filled at call sites.
# ---------------------------------------------------------------------------

signal_chain_latency = Histogram(
    "signal_chain_latency_seconds",
    "Latency of each stage in the signal chain",
    labelnames=["stage", "symbol"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

risk_check_duration = Histogram(
    "risk_check_duration_seconds",
    "Duration of risk engine checks",
    labelnames=["check_type"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5),
)

risk_rejection_total = Counter(
    "risk_rejection_total",
    "Total risk engine rejections",
    labelnames=["reason"],
)

risk_utilization_ratio = Gauge(
    "risk_utilization_ratio",
    "Current risk utilization as a ratio of limit",
    labelnames=["dimension"],
)

order_slippage_bps = Histogram(
    "order_slippage_bps",
    "Order slippage in basis points",
    labelnames=["exchange", "symbol", "direction"],
    buckets=(0, 1, 2, 5, 10, 20, 50, 100),
)

order_fill_latency = Histogram(
    "order_submit_to_fill_seconds",
    "Time from order submission to fill",
    labelnames=["exchange", "symbol", "order_type"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
)

agent_heartbeat_age = Gauge(
    "agent_heartbeat_age_seconds",
    "Seconds since last agent heartbeat",
    labelnames=["agent"],
)

event_bus_consumer_lag = Gauge(
    "event_bus_consumer_lag",
    "Consumer lag in messages behind stream head",
    labelnames=["consumer", "stream"],
)

portfolio_equity = Gauge(
    "portfolio_equity",
    "Total portfolio equity value",
    labelnames=["environment"],
)

portfolio_drawdown = Gauge(
    "portfolio_drawdown_from_peak",
    "Portfolio drawdown from peak equity",
    labelnames=["environment"],
)

strategy_sharpe_rolling = Gauge(
    "strategy_sharpe_rolling_7d",
    "Rolling 7-day Sharpe ratio per strategy",
    labelnames=["strategy", "environment"],
)

feature_staleness = Gauge(
    "feature_staleness_seconds",
    "Seconds since features were last computed",
    labelnames=["symbol", "feature_set"],
)

# Events routed to a dead-letter queue, by service and reason.
# DeadLetterQueue (platform_reliability.dlq) increments this BEFORE
# attempting the NATS publish, so the counter is accurate even when the
# dlq.* stream itself is unavailable, so dead-lettering always has a
# metric to alert on.
#
# Alerting recipe: EventDlqRateHigh in infrastructure/prometheus/alerts.yml.
event_dlq_total = Counter(
    "event_dlq_total",
    "Events routed to a service's dead-letter queue",
    labelnames=["service", "reason"],
)

# Paper-side drift between portfolio.positions (NATS-mirrored from
# paper-execution-svc) and trading.paper_positions (paper-exec's
# authoritative ledger). Drift > 0 indicates the mirroring is broken
# — the watchdog uses this metric to decide whether paper rows are
# trustworthy.
#
# Alerting recipe:
#   alert: PaperPortfolioDrift
#   expr: paper_portfolio_drift_rows > 0
#   for: 2m
paper_portfolio_drift_rows = Gauge(
    "paper_portfolio_drift_rows",
    "Mismatched (symbol, strategy_id) pairs between portfolio.positions paper view "
    "and trading.paper_positions; non-zero means watchdog skips paper actions.",
)

watchdog_paper_skipped_total = Counter(
    "watchdog_paper_skipped_total",
    "Watchdog ticks where paper violations were dropped because paper drift was detected. "
    "Each tick counts once if any paper position would have been acted on.",
)


# ---------------------------------------------------------------------------
# Hardening / reliability metrics
# ---------------------------------------------------------------------------

http_requests_total = Counter(
    "http_requests_total",
    "HTTP requests received",
    labelnames=["service", "method", "path", "status"],
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    labelnames=["service", "method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

auth_failures_total = Counter(
    "auth_failures_total",
    "Authentication or authorization failures",
    labelnames=["service", "reason"],
)

idempotency_hits_total = Counter(
    "idempotency_hits_total",
    "Requests rejected or short-circuited by the idempotency store",
    labelnames=["service", "outcome"],
)

retry_attempts_total = Counter(
    "retry_attempts_total",
    "Retry attempts performed by the reliability layer",
    labelnames=["service", "operation", "outcome"],
)

circuit_breaker_state = Gauge(
    "circuit_breaker_state",
    "Current circuit breaker state (0=closed, 1=half_open, 2=open)",
    labelnames=["service", "name"],
)

dead_letter_total = Counter(
    "dead_letter_total",
    "Messages sent to a dead-letter queue",
    labelnames=["service", "stream"],
)

stale_data_rejections_total = Counter(
    "stale_data_rejections_total",
    "Operations refused because upstream data was stale",
    labelnames=["service", "source"],
)

# ---------------------------------------------------------------------------
# Outbox pattern metrics
# ---------------------------------------------------------------------------
#
# Emitted by :class:`platform_events.outbox.OutboxDispatcher` on every
# sample cycle. Together these answer three operator questions:
#
#   * Is the backlog growing? ``outbox_pending_rows`` trends up.
#   * Is anything stuck? ``outbox_oldest_pending_age_seconds`` climbs.
#   * Have rows given up? ``outbox_poison_rows`` becomes non-zero.
#
# ``outbox_backpressure_rejections_total`` is emitted by the SERVICE,
# not the dispatcher — it counts intents the service refused because
# the backlog is over-threshold.

outbox_pending_rows = Gauge(
    "outbox_pending_rows",
    "Outbox rows with status='pending' awaiting publish",
    labelnames=["dispatcher"],
)

outbox_aged_pending_rows = Gauge(
    "outbox_aged_pending_rows",
    "Outbox rows pending for longer than the aging threshold",
    labelnames=["dispatcher", "age_threshold_s"],
)

outbox_oldest_pending_age_seconds = Gauge(
    "outbox_oldest_pending_age_seconds",
    "Age in seconds of the oldest pending outbox row (0 if none)",
    labelnames=["dispatcher"],
)

outbox_poison_rows = Gauge(
    "outbox_poison_rows",
    "Outbox rows whose retry budget was exhausted (status='poison')",
    labelnames=["dispatcher"],
)

outbox_backpressure_rejections_total = Counter(
    "outbox_backpressure_rejections_total",
    "Intents rejected because the outbox backlog was over threshold",
    labelnames=["service", "reason"],
)

# ============================================================
# Order management metrics
# ============================================================


# Trailing-stop lifecycle.
trailing_stop_hwm_advances_total = Counter(
    "trailing_stop_hwm_advances_total",
    "Times the trailing-stop HWM has advanced (watchdog scheduler)",
    labelnames=("symbol", "strategy_id"),
)

trailing_stop_breaches_total = Counter(
    "trailing_stop_breaches_total",
    "Times the watchdog Rule F has fired (trailing-stop breach detected)",
    labelnames=("symbol", "strategy_id"),
)


# ATR-at-entry as a percentage of entry price. Useful for verifying real
# ATR is being used (much smaller than the 2.5% heuristic in calm regime).
atr_at_entry_pct = Histogram(
    "atr_at_entry_pct",
    "ATR/entry_price * 100 at the bar of intent emission",
    labelnames=("symbol",),
    buckets=(0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.5, 5.0, 7.5),
)

# ---------------------------------------------------------------------------
# Drawdown-conditional strategy pause
# ---------------------------------------------------------------------------
#
# Fires each time a strategy is flagged is_degraded via the 24h cumulative-
# loss detector added in evaluate_trades. Distinct from the existing
# drift-flag counters because this detector bypasses the >=10-trade sample
# requirement, so a fast run of losing trades (say five in 24h) is caught
# before the sample-size-gated flags could engage.
#
# Alerting recipe:
#   alert: StrategyDailyDrawdownBreach
#   expr: increase(strategy_daily_drawdown_breach_total[1h]) > 0
#   for: 0m
#   annotations:
#     summary: "Strategy {{ $labels.strategy_id }} triggered 24h drawdown pause"

strategy_daily_drawdown_breach_total = Counter(
    "strategy_daily_drawdown_breach_total",
    "Times a strategy was flagged is_degraded via the 24h drawdown breach detector",
    labelnames=("strategy_id",),
)


# ---------------------------------------------------------------------------
# Strategy registry — bucket utilisation
# ---------------------------------------------------------------------------
#
# Updated on every strategy create / update / delete in strategy-registry-svc.
# Enables a Grafana alert on:
#   strategy_registry_bucket_utilisation_pct{bucket="conservative"} > 140
# (or whichever CAPITAL_ALLOCATION_BUCKET_CAP_CONSERVATIVE is set to).
#
# The startup-time bucket audit (strategy_registry_svc.main) also uses this
# gauge — it sets the initial value during lifespan startup and logs a WARNING
# for any bucket that is already over its cap at service start.
#
# Alerting recipe:
#   alert: BucketCapExceeded
#   expr: strategy_registry_bucket_utilisation_pct{bucket="conservative"} > 140
#         OR strategy_registry_bucket_utilisation_pct{bucket="dynamic"} > 30
#   for: 2m
#   annotations:
#     summary: "Strategy bucket {{ $labels.bucket }} is over its allocation cap"

strategy_registry_bucket_utilisation_pct = Gauge(
    "strategy_registry_bucket_utilisation_pct",
    "Sum of max_allocation_pct for all ACTIVE strategies per bucket "
    "(conservative or dynamic). Updated on every create/update/delete in "
    "strategy-registry-svc. Over-cap when > CAPITAL_ALLOCATION_BUCKET_CAP_{BUCKET}.",
    labelnames=("bucket",),
)


# ---------------------------------------------------------------------------
# FundingRateIngester catch-up replay metrics
# ---------------------------------------------------------------------------
#
# Emitted by ``FundingRateIngester._run_catch_up_replay()`` at startup.
# The catch-up path fires when market-data-svc restarts after an outage
# and the DB's last funding_time per symbol is older than
# MARKET_DATA_FUNDING_CATCH_UP_LAG_THRESHOLD_HOURS (default 16h).
#
# These metrics make the catch-up visible on the Grafana dashboard and
# allow an alert on failed replays:
#
#   alert: FundingCatchUpFailed
#   expr: increase(funding_ingester_catch_up_total{outcome="failed"}[1h]) > 0
#   for: 0m
#
# funding_ingester_catch_up_total{symbol, outcome}
#   Incremented once per symbol per startup. outcome labels:
#     "replayed"               — lag > threshold, backfill fetch issued
#     "skipped_under_threshold" — lag ≤ threshold, no fetch needed
#     "failed"                 — exception during fetch or DB write
#
# funding_ingester_catch_up_rows_inserted_total{symbol}
#   Count of historical funding rows successfully backfilled.
#   Useful for tracking how much data was recovered on each restart.

funding_ingester_catch_up_total = Counter(
    "funding_ingester_catch_up_total",
    "Catch-up replays initiated at FundingRateIngester start, by outcome.",
    labelnames=["symbol", "outcome"],  # "replayed" | "skipped_under_threshold" | "failed"
)

funding_ingester_catch_up_rows_inserted_total = Counter(
    "funding_ingester_catch_up_rows_inserted_total",
    "Number of historical funding rows backfilled via catch-up replay.",
    labelnames=["symbol"],
)


# ---------------------------------------------------------------------------
# Candle chart query metrics (dashboard Markets/Charts page)
# ---------------------------------------------------------------------------
#
# Emitted by market-data-svc ``/api/v1/candles``. ``source`` distinguishes
# native interval reads from time_bucket aggregation; ``fallback`` marks
# queries whose bounded scan window came back underfilled and required a
# full-history rescan (expected to be rare — worth an alert if it starts
# dominating, since full scans pay ~180ms planning across all chunks).

candle_queries_total = Counter(
    "candle_queries_total",
    "Candle chart queries served, by interval and serving mode.",
    labelnames=["service", "interval", "source", "fallback"],  # source: "native" | "aggregate"
)

candle_query_duration_seconds = Histogram(
    "candle_query_duration_seconds",
    "End-to-end DB duration of candle chart queries.",
    labelnames=["service", "source"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)

# Live candle WebSocket fan-out (api-gateway /ws/candles).
# candle_ws_clients tracks currently-subscribed dashboard sockets;
# candle_ws_messages_sent_total counts delivered candle frames.

candle_ws_clients = Gauge(
    "candle_ws_clients",
    "Currently connected live-candle WebSocket subscribers.",
    labelnames=["service"],
)

candle_ws_messages_sent_total = Counter(
    "candle_ws_messages_sent_total",
    "Live candle frames delivered to WebSocket subscribers.",
    labelnames=["service"],
)
