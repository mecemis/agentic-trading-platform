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
# dlq.* stream itself is unavailable. Origin: the 2026-07-02 schema-halt
# incident — feature-engine DLQ'd 12,406 candle events over ~9h with no
# metric to alert on (docs/runbooks/2026-07-02-signal-chain-diagnosis.md §6).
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
# trustworthy. See
# docs/runbooks/2026-05-08-paper-portfolio-drift-and-fix.md for the
# incident this metric guards against.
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

# Live-side analog of paper_portfolio_drift_rows. Computed by aggregating
# net signed quantity from ``live_execution.orders`` (live-exec's
# authoritative ledger) and comparing to portfolio.positions live view.
# Same incident class — if mirroring breaks, watchdog acting on stale
# live data could double real money positions on the exchange.


# ---------------------------------------------------------------------------
# Reconciliation-svc metrics
# ---------------------------------------------------------------------------
#
# reconciliation-svc compares internal state against the exchange. Without
# instrumentation, drift detection is silent — operators only know if they
# manually query the DB. These metrics expose cycle health + unresolved
# discrepancy counts so Alertmanager can fire on:
#   * service silence (no cycles in 15 min — operator restart needed)
#   * unresolved drift accumulating (count > 0 for 5 min — investigate)
#   * cycle errors spiking (exchange API problems)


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

# ---------------------------------------------------------------------------
# Reconciliation gate metrics
# ---------------------------------------------------------------------------
#
# The gate is fail-closed by design, but a silent "I'm healthy but
# can't persist anything" failure mode would still be invisible
# without these. Persistence failures are cheap to count and lagging
# them lets operators catch a half-broken DB connection long before
# the consecutive-failures trip wire flips the gate unhealthy.


# Canonical-sync safety net.
#
# The gate's NATS subscription only covers DETECTION events —
# reconciliation-svc v1 does not emit a "resolved" event, so a
# discrepancy resolved canonically (auto-cleared by the cycle, or
# operator-initiated via SQL or future API) leaves a stale row in
# `live_execution.reconciliation_state` blocking the gate forever.
#
# A periodic background task polls `reconciliation.discrepancies` and
# bulk-updates mirror's `resolved_at` for any rows resolved in canonical
# but not in mirror. These two counters give operators visibility into
# whether the safety net is doing work and whether it's healthy.
#   * resolved_total: count of mirror rows the sync cleared (delta per
#     iteration is summed in). A non-zero rate here means the sync is
#     actively correcting drift.
#   * failures_total: count of iterations where the sync raised. A
#     sustained rate here means the cross-schema query is broken (e.g.
#     permissions revoked, network issue) and operators should investigate.


# ---------------------------------------------------------------------------
# Mutator metrics (Phase 1.5.A observability)
# ---------------------------------------------------------------------------
#
# Wired by ``apps/learning-agent/src/learning_agent/mutator/scheduler.py``
# at the end of every tick. Catches the class of bug that hid mutator
# silence for 3+ days starting 2026-05-05 — silence was only diagnosed
# by manual log grep + DB query because nothing alerted on it.
#
# The Counter / Gauge pair is the standard pattern for "did the loop
# do work this tick?":
#   * mutator_ticks_total{status} — count of all ticks regardless of
#     outcome (rate gives ticks-per-hour)
#   * mutator_parents_eligible — instantaneous count of parents that
#     passed eligibility (Gauge so it reflects current state)
#   * mutator_variants_persisted_total — count of variants written
#     since process start (rate gives variants-per-hour)
#   * mutator_skipped_total{reason} — why ticks didn't produce variants
#
# Alerting recipe (in alerts.yml):
#   alert: MutatorSilent
#   expr: rate(mutator_variants_persisted_total[6h]) == 0
#         AND mutator_parents_eligible > 0
#   for: 1h
# That captures "we have parents but no variants are flowing."


# ---------------------------------------------------------------------------
# Regime-agent emission metrics (Phase 1.5.B observability)
# ---------------------------------------------------------------------------
#
# Catches the class of incident from 2026-05-08 05:11-05:59 UTC where the
# DNS outage made the upstream pipeline silent and regime-agent stopped
# emitting. The watcher caught it in 26 min via log staleness check;
# the metric below makes the same alert fire in 1 Prometheus eval cycle
# (15s) once a few periods of zero emissions accumulate.


# ---------------------------------------------------------------------------
# Harvester metrics (Phase 1.5.A observability)
# ---------------------------------------------------------------------------
#
# Bumps at every harvester tick. The autonomous evolution loop is:
# harvester (paper trades → eval reports) → mutator → applier → harvester.
# When trade activity drops, harvester output drops, mutator goes silent
# (PR #77 widened the lookback to compensate). These metrics surface
# harvester health on the same Prometheus dashboard as mutator metrics.


# ---------------------------------------------------------------------------
# Backtest applier metrics (Phase 1.5.A observability — final piece)
# ---------------------------------------------------------------------------
#
# Closes the autonomous-loop observability triangle. The applier picks
# up unevaluated strategy_candidates and runs them through the backtest
# engine. Without this loop, mutator variants accumulate without ever
# being evaluated → no new evaluation_reports → mutator's lookback
# window stays empty → loop stalls. PR #78 enabled the loop in
# run_all.sh; these metrics make its health visible.


# ---------------------------------------------------------------------------
# Promoter + Applier scheduler tick metrics (2026-05-10 observability gap)
# ---------------------------------------------------------------------------
#
# Closes the autonomous-loop observability gap surfaced by post-R26
# pulse-check: harvester / mutator / backtest schedulers all emitted
# ticks_total at end of tick, but promoter and applier only had log
# lines (``promoter_tick_finished`` / ``applier_tick_finished``). When
# either loop stalls, the only signal is silence in logs — invisible
# to Prometheus. Adding the counters makes the alert rule
# ``rate(<loop>_ticks_total[15m]) == 0`` work for ALL four candidate
# loops in the autonomous evolution pipeline.


# ---------------------------------------------------------------------------
# Carver shadow A/B + primary metrics (R22 / R12 — PRs #172, #181)
# ---------------------------------------------------------------------------
#
# When carver_shadow_enabled is on, every OPEN intent emits a
# ``position_sizing_shadow_compare`` log line. These metrics surface
# the same data to Prometheus so operators can dashboard the A/B
# delta over time without grepping logs.
#
# When use_carver_primary is also on, the primary sizer becomes
# CarverPrimarySizer. Operators want a count of how often the Carver
# path was actually used vs how often it fell back to FixedFractional
# (snapshot missing, strategy not in weights, etc.).


# ---------------------------------------------------------------------------
# Phase 2 D17-18 (2026-05-10): progressive drawdown scaling
# ---------------------------------------------------------------------------
#
# Counts intents where the drawdown scaler reduced position size.
# Bucket label distinguishes the three step-function tiers:
#   "halved"     — dd in [halve_at, quarter_at)  → ×0.50
#   "quartered"  — dd in [quarter_at, close_at)  → ×0.25
#   "closed"     — dd >= close_at                → ×0.00
#
# Use case: dashboard panel "scaled-down sizings per strategy per day"
# tells the operator how often progressive sizing is firing in
# production. If a strategy hits "closed" repeatedly, that's a
# retirement-gate candidate signal too.


# ---------------------------------------------------------------------------
# Enrichment cycle metrics (R23 — PR #182)
# ---------------------------------------------------------------------------
#
# The enrichment orchestrator runs externally (cron / launchd /
# CronJob) and emits structured-JSON outcomes. These Prometheus
# metrics let an operator dashboard:
#
# - which enrichments are running
# - how often they fail
# - whether any have a stale snapshot (not run recently)
#
# The orchestrator script imports these and increments / sets them
# per task outcome. Because the orchestrator is a one-shot script
# (not a long-running service), it uses Pushgateway OR writes a
# textfile-collector file. See R23 runbook for the wiring choice.


# ---------------------------------------------------------------------------
# R26: Hybrid HMM-confidence gating
# ---------------------------------------------------------------------------
#
# Counts how often strategy-decision-agent scaled an emitted signal's
# confidence by the HMM bull-state posterior. Only fires when
# ``hmm_confidence_scale_enabled=true`` AND ``hmm_bull_prob`` is present
# AND signal direction is long/short. Used to:
#
# - Verify the gate is firing in production (rate > 0 when flag is on).
# - Compare scaled-vs-unscaled rates per symbol when rolling out
#   the flag selectively.
# - Drive the rollback alert: if the flag was flipped on but the
#   counter stays at 0, regime-agent likely isn't publishing
#   ``hmm_bull_prob`` (HMM uncalibrated) and the gate is silently
#   no-op'ing.


# ============================================================
# Order Management Architecture v1 metrics (Phase 7.2, 2026-05-18)
# ============================================================


# Trailing-stop lifecycle.
trailing_stop_hwm_advances_total = Counter(
    "trailing_stop_hwm_advances_total",
    "Times the trailing-stop HWM has advanced (Phase 2 scheduler)",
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
# Phase 8.1 (B8) — Drawdown-conditional strategy pause
# ---------------------------------------------------------------------------
#
# Fires each time a strategy is flagged is_degraded via the 24h cumulative-
# loss detector added in evaluate_trades. Distinct from the existing
# drift-flag counters because this detector bypasses the >=10-trade sample
# requirement — it is specifically designed to catch the tsmom-bnb-v1
# pattern (5 intents in 24h, all losing) that the older flags couldn't
# engage in time.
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
# Strategy registry — bucket utilisation (2026-05-19 drift prevention)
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
# B2 Phase 1: Cont/Wagalath fire-sale stress index
# ---------------------------------------------------------------------------
#
# Computed every 5 minutes by the stress_index_worker in regime-agent.
# Captures coordinated cross-asset variance + correlation spikes (the
# Cont/Wagalath fire-sale cascade signature).
#
# Threshold calibrated from 109-day BTC+ETH backtest (2026-05-19):
#   log(SI) > 4.6  ≡  SI > 100  ≡  ~p99.3 of observed bars (~200/year)
#
# Alerting recipe:
#   alert: B2StressIndexThresholdBreach
#   expr: increase(b2_stress_index_threshold_breaches_total[15m]) > 0
#   for: 0m
#   annotations:
#     summary: "Fire-sale stress index breach on {{ $labels.symbols_set }}"
#
# b2_stress_index gauge can drive a Grafana time-series panel. For
# readability use log scale — median is ~0.24, spikes reach 5000+.


# ---------------------------------------------------------------------------
# B2-Phase2: Position-sizing downsize gate metrics
# ---------------------------------------------------------------------------
#
# The downsize gate (position_sizing_agent/b2_downsize_gate.py) applies a
# multiplicative factor to new intent position sizes when the Cont/Wagalath
# stress index exceeds the configured threshold.
#
# Three metrics:
#
# b2_downsize_gate_evaluations_total{outcome}
#   Counts every gate evaluation. outcome labels:
#     'normal'             — log(SI) <= threshold; full size applied
#     'downsized'          — log(SI) > threshold; size multiplied by factor
#     'skipped_no_stress_data' — regime-agent unreachable / no data; factor=1.0
#
# b2_downsize_gate_active_count
#   Gauge: number of intents in the current sizing tick that were throttled.
#   Useful for dashboards showing "how many intents are currently affected".
#   Reset to 0 at start of each sizer tick.


# ---------------------------------------------------------------------------
# FundingRateIngester catch-up replay metrics (2026-05-19 gap RCA preventive #2)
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

# Live candle WebSocket fan-out (api-gateway /ws/candles, Phase 2).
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


# ---------------------------------------------------------------------------
# Live-book activity metrics (June-2026 silent-halt preventive)
# ---------------------------------------------------------------------------
#
# Emitted by live-execution-svc's approved-intent handler. Their whole
# purpose is the "book is supposed to be trading but isn't" alerts in
# infrastructure/prometheus/alerts.yml (group: live-book-activity) —
# the June 2026 27-day halt had exactly this signature: intents kept
# arriving, the reconciliation gate blocked every one, zero fills, and
# no monitor was watching that combination.
#
# live_intents_received_total{environment}
#   Every approved intent that reaches the handler (before any gate).
# live_intents_blocked_total{environment, reason}
#   Intents that short-circuited before exchange submit. reason:
#   "kill_switch" | "not_running" | "stale_intent" |
#   "reconciliation_gate" | "outbox_backpressure"
# live_fills_total{environment}
#   Orders that came back from the exchange as filled.
#
# All series MUST be zero-initialized at service construction —
# increase() over a nonexistent series returns no data and the alert
# silently never fires on a fresh process.


