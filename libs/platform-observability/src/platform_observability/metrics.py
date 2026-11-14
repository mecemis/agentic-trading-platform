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
live_portfolio_drift_rows = Gauge(
    "live_portfolio_drift_rows",
    "Mismatched (symbol, strategy_id) pairs between portfolio.positions live view "
    "and aggregated live_execution.orders net positions; non-zero means watchdog "
    "skips live actions.",
)

watchdog_live_skipped_total = Counter(
    "watchdog_live_skipped_total",
    "Watchdog ticks where live violations were dropped because live drift was detected. "
    "Each tick counts once if any live position would have been acted on.",
)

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

reconciliation_cycles_total = Counter(
    "reconciliation_cycles_total",
    "Reconciliation cycles by environment and status. Increments at the END of "
    "each cycle (rate gives cycles-per-hour; status='errored' means the adapter "
    "raised, status='completed' means the classifier ran).",
    labelnames=["environment", "status"],
)

reconciliation_cycle_duration_seconds = Histogram(
    "reconciliation_cycle_duration_seconds",
    "End-to-end duration of a reconciliation cycle: adapter fetch + projection "
    "load + classifier + persistence. Long tail indicates exchange API latency.",
    labelnames=["environment"],
    buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)

reconciliation_discrepancies_unresolved = Gauge(
    "reconciliation_discrepancies_unresolved",
    "Count of unresolved discrepancies (resolved_at IS NULL) by class and "
    "severity. Updated on every reconciliation cycle. > 0 sustained means real "
    "internal-vs-exchange drift; operators should investigate before continuing "
    "to trade.",
    labelnames=["environment", "discrepancy_class", "severity"],
)

# Auto kill-switch engagement events from reconciliation-svc.
# Tracks both real engagements and dry-run (would-have-fired) events.
# During the observation period after first enabling
# ``auto_kill_switch_enabled``, set ``auto_kill_switch_dry_run=true``
# and watch this counter for 1+ week. If ``mode="dry_run"`` ticks at
# unexpected times, the trigger logic needs tuning before real
# engagement is safe.
reconciliation_auto_kill_switch_events_total = Counter(
    "reconciliation_auto_kill_switch_events_total",
    "Auto kill-switch trigger events from reconciliation-svc by mode "
    "and outcome. mode='engaged' = real engagement; mode='dry_run' = "
    "logged-only (would have fired). outcome='success'/'http_error'/"
    "'already_engaged_by_operator'.",
    labelnames=["environment", "mode", "outcome"],
)

# live-execution-svc reconciliation GATE readiness. The gate fail-closes
# (rejects every intent) until its startup replay barrier drains and it flips
# ready. Origin: the 2026-07-04 halt — the barrier task exited without setting
# ready, so the gate stayed not-ready for ~36h and the book rejected every
# approved intent with no recovery and no direct alert (caught only by the 6h
# LiveBookSilentWhileIntentsFlow proxy, ~a day late). These back the direct
# ReconciliationGateStuckNotReady alert + surface the watchdog's force-recovery.
reconciliation_gate_ready = Gauge(
    "reconciliation_gate_ready",
    "Live-exec reconciliation gate readiness (1=ready and passing intents, 0=not ready / fail-closed)",
    labelnames=["environment"],
)

reconciliation_gate_not_ready_seconds = Gauge(
    "reconciliation_gate_not_ready_seconds",
    "Seconds the reconciliation gate has been not-ready since start (0 when ready)",
    labelnames=["environment"],
)

reconciliation_gate_readiness_recovered_total = Counter(
    "reconciliation_gate_readiness_recovered_total",
    "Times the readiness watchdog force-readied a gate whose barrier hung past the grace window",
    labelnames=["environment"],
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

# ---------------------------------------------------------------------------
# Reconciliation gate metrics
# ---------------------------------------------------------------------------
#
# The gate is fail-closed by design, but a silent "I'm healthy but
# can't persist anything" failure mode would still be invisible
# without these. Persistence failures are cheap to count and lagging
# them lets operators catch a half-broken DB connection long before
# the consecutive-failures trip wire flips the gate unhealthy.

reconciliation_gate_persistence_failures_total = Counter(
    "reconciliation_gate_persistence_failures_total",
    "Upsert failures while projecting reconciliation discrepancies into the gate table",
    labelnames=["environment"],
)

reconciliation_gate_unhealthy_transitions_total = Counter(
    "reconciliation_gate_unhealthy_transitions_total",
    "Times the gate flipped from healthy to unhealthy due to consecutive persistence failures",
    labelnames=["environment"],
)

reconciliation_gate_env_mismatch_dropped_total = Counter(
    "reconciliation_gate_env_mismatch_dropped_total",
    "Reconciliation events dropped because payload.environment did not match the gate's environment",
    labelnames=["expected", "observed"],
)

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

reconciliation_gate_canonical_sync_resolved_total = Counter(
    "reconciliation_gate_canonical_sync_resolved_total",
    "Mirror rows auto-resolved by polling the canonical reconciliation.discrepancies table",
    labelnames=["environment"],
)

reconciliation_gate_canonical_sync_failures_total = Counter(
    "reconciliation_gate_canonical_sync_failures_total",
    "Iterations where the periodic canonical-sync task raised an exception",
    labelnames=["environment"],
)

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

mutator_ticks_total = Counter(
    "mutator_ticks_total",
    "Mutator scheduler ticks completed, by status",
    labelnames=["status"],
)

mutator_parents_eligible = Gauge(
    "mutator_parents_eligible",
    "Number of parents passing eligibility filters at the most recent tick",
)

mutator_parents_seen = Gauge(
    "mutator_parents_seen",
    "Total candidate parents seen at the most recent tick (eligible + skipped)",
)

mutator_variants_persisted_total = Counter(
    "mutator_variants_persisted_total",
    "Variants successfully persisted to strategy_candidates",
)

mutator_skipped_total = Counter(
    "mutator_skipped_total",
    "Parents skipped at this tick by reason (low_trades, quota_exhausted, "
    "inactive_lineage, terminal_stage, no_parent, no_proposals)",
    labelnames=["reason"],
)

# ---------------------------------------------------------------------------
# Regime-agent emission metrics (Phase 1.5.B observability)
# ---------------------------------------------------------------------------
#
# Catches the class of incident from 2026-05-08 05:11-05:59 UTC where the
# DNS outage made the upstream pipeline silent and regime-agent stopped
# emitting. The watcher caught it in 26 min via log staleness check;
# the metric below makes the same alert fire in 1 Prometheus eval cycle
# (15s) once a few periods of zero emissions accumulate.

regime_emissions_total = Counter(
    "regime_emissions_total",
    "Regime classification events published by regime-agent",
    labelnames=["symbol", "regime"],
)

regime_emissions_suppressed_total = Counter(
    "regime_emissions_suppressed_total",
    "Regime events suppressed by the cooldown / neutral-skip filters",
    labelnames=["symbol", "reason"],
)

regime_adaptive_buffer_size = Gauge(
    "regime_adaptive_buffer_size",
    "Per-symbol adaptive-threshold buffer size (≥ min_observations means warmup complete)",
    labelnames=["symbol"],
)

# ---------------------------------------------------------------------------
# Harvester metrics (Phase 1.5.A observability)
# ---------------------------------------------------------------------------
#
# Bumps at every harvester tick. The autonomous evolution loop is:
# harvester (paper trades → eval reports) → mutator → applier → harvester.
# When trade activity drops, harvester output drops, mutator goes silent
# (PR #77 widened the lookback to compensate). These metrics surface
# harvester health on the same Prometheus dashboard as mutator metrics.

harvester_ticks_total = Counter(
    "harvester_ticks_total",
    "Harvester scheduler ticks completed, by status",
    labelnames=["status"],
)

harvester_pairs_processed = Gauge(
    "harvester_pairs_processed",
    "Pairs evaluated at the most recent tick",
)

harvester_pairs_persisted_total = Counter(
    "harvester_pairs_persisted_total",
    "Pairs that produced a fresh evaluation_report",
)

harvester_pairs_no_trades_total = Counter(
    "harvester_pairs_no_trades_total",
    "Pairs that had no new trades since the previous tick",
)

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

backtest_ticks_total = Counter(
    "backtest_ticks_total",
    "Backtest applier scheduler ticks completed, by status",
    labelnames=["status"],
)

backtest_candidates_persisted_total = Counter(
    "backtest_candidates_persisted_total",
    "Backtest evaluation_reports persisted by the applier",
)

backtest_candidates_failed_total = Counter(
    "backtest_candidates_failed_total",
    "Backtest runs that returned non-2xx or raised, by reason",
    labelnames=["reason"],
)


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

promoter_ticks_total = Counter(
    "promoter_ticks_total",
    "Promoter scheduler ticks completed, by status",
    labelnames=["status"],
)

promoter_proposals_created_total = Counter(
    "promoter_proposals_created_total",
    "Promotion proposals written to learning.promotion_proposals",
)

applier_ticks_total = Counter(
    "applier_ticks_total",
    "Applier scheduler ticks completed, by status",
    labelnames=["status"],
)

applier_proposals_applied_total = Counter(
    "applier_proposals_applied_total",
    "Applier proposals successfully applied (paper or live)",
    labelnames=["env"],
)

applier_proposals_failed_total = Counter(
    "applier_proposals_failed_total",
    "Applier proposals that errored during apply",
)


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

position_sizing_shadow_compare_total = Counter(
    "position_sizing_shadow_compare_total",
    "Per-intent shadow vs primary comparison events emitted",
    labelnames=["strategy_id", "symbol", "bigger"],
)

position_sizing_shadow_delta_pct = Histogram(
    "position_sizing_shadow_delta_pct",
    "Per-intent percentage difference between shadow and primary notional",
    labelnames=["strategy_id"],
    # Buckets cover -100% (shadow much smaller) → +500% (shadow much bigger).
    buckets=(-100.0, -50.0, -25.0, -10.0, 0.0, 10.0, 25.0, 50.0, 100.0, 200.0, 500.0),
)

# CVD against-flow modulator — SHADOW ONLY (2026-07 sprint N2/D1). Counts the
# would-apply multiplier per VSC intent; ``direction`` ∈ {against_flow, with_flow}.
# No sizing effect — this is the forward-shadow instrumentation feeding the
# capital-bearing decision (scripts/cvd_shadow_summary.py).
position_sizing_cvd_shadow_total = Counter(
    "position_sizing_cvd_shadow_total",
    "Per-intent CVD against-flow shadow multiplier computations (log-only)",
    labelnames=["strategy_id", "symbol", "direction"],
)

position_sizing_carver_idm = Gauge(
    "position_sizing_carver_idm",
    "Most-recent Instrument Diversification Multiplier loaded by the shadow sizer",
)

position_sizing_carver_strategies_loaded = Gauge(
    "position_sizing_carver_strategies_loaded",
    "Number of strategies in the loaded Carver weights snapshot",
)

position_sizing_method_total = Counter(
    "position_sizing_method_total",
    "Sizing decisions by primary method actually used",
    labelnames=["method"],  # 'fixed_fractional' | 'carver_primary' | 'fixed_notional'
)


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

position_sizing_drawdown_scale_total = Counter(
    "position_sizing_drawdown_scale_total",
    "Sizings where drawdown scaler reduced position size, by bucket",
    labelnames=["strategy_id", "bucket"],
)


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

enrichment_task_runs_total = Counter(
    "enrichment_task_runs_total",
    "Enrichment task invocations by task and outcome",
    labelnames=["task", "outcome"],  # outcome: 'succeeded' | 'failed' | 'skipped'
)

enrichment_task_duration_seconds = Histogram(
    "enrichment_task_duration_seconds",
    "Duration of enrichment task invocations",
    labelnames=["task"],
    buckets=(0.5, 1.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 600.0),
)

enrichment_snapshot_age_seconds = Gauge(
    "enrichment_snapshot_age_seconds",
    "Age of the most-recent snapshot per enrichment task",
    labelnames=["task"],
)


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

strategy_decision_hmm_confidence_scale_total = Counter(
    "strategy_decision_hmm_confidence_scale_total",
    "Strategy-decision-agent applied HMM-confidence scaling to an emitted signal",
    labelnames=["symbol", "direction"],
)

# ============================================================
# Order Management Architecture v1 metrics (Phase 7.2, 2026-05-18)
# ============================================================

# Per-intent leverage emission distribution. Strategy-decision-agent
# emits via compute_leverage(); useful for verifying the dynamic-leverage
# formula produces sensible values across the active book.
intent_leverage_emitted = Histogram(
    "intent_leverage_emitted",
    "Per-intent leverage value emitted by strategy-decision-agent",
    labelnames=("family", "symbol"),
    buckets=(1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 12.5, 15.0, 20.0),
)

# Native bracket placement / cancellation lifecycle counters.
bracket_placed_total = Counter(
    "bracket_placed_total",
    "Native exchange-side bracket orders placed by live-execution-svc",
    labelnames=("bracket_type", "symbol"),
)

bracket_cancelled_total = Counter(
    "bracket_cancelled_total",
    "Native exchange-side bracket orders cancelled (by our side closing)",
    labelnames=("bracket_type", "symbol"),
)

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

# Vol-regime classification counters — fires on every regime publication.
vol_regime_classifications_total = Counter(
    "vol_regime_classifications_total",
    "Vol regime classifications emitted by regime-agent",
    labelnames=("vol_regime", "symbol"),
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
# for any bucket that is already over its cap at service start. This catches
# the class of drift that produced the funding_arb 602% → 140% cap miss
# documented in docs/runbooks/2026-05-19-b11-promotion-playbook.md.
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

b2_stress_index = Gauge(
    "b2_stress_index",
    "Cont/Wagalath fire-sale stress index (variance_stress × correlation_stress) "
    "over BTC+ETH 5m returns. Calm median ~0.24; log(SI) > 4.6 (SI > 100) "
    "signals a coordinated cross-asset cascade. Updated every 5 minutes.",
    labelnames=["symbols_set"],
)

b2_stress_index_evaluations_total = Counter(
    "b2_stress_index_evaluations_total",
    "Number of stress-index evaluation ticks by outcome. "
    "outcome='computed' means the index was successfully computed and the gauge updated; "
    "outcome='insufficient_data' means the DB returned fewer bars than the "
    "BASELINE_BARS + RECENT_BARS window requires; "
    "outcome='db_error' means the candle query raised; "
    "outcome='exception' means an unexpected error occurred in the tick.",
    labelnames=["outcome"],  # "computed" | "insufficient_data" | "db_error" | "exception"
)

b2_stress_index_threshold_breaches_total = Counter(
    "b2_stress_index_threshold_breaches_total",
    "Number of 5-minute ticks where log(stress_index) > threshold "
    "(default 4.6 = ln(100)). A non-zero rate here means the market is "
    "in a coordinated-cascade regime. See stress_index_worker.py for the "
    "WARN log that accompanies each breach.",
    labelnames=["symbols_set"],
)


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

b2_downsize_gate_evaluations_total = Counter(
    "b2_downsize_gate_evaluations_total",
    "Number of B2-Phase2 downsize gate evaluations by outcome. "
    "outcome='normal' — gate below threshold, full size. "
    "outcome='downsized' — gate fired, position size reduced. "
    "outcome='skipped_no_stress_data' — stress index unavailable, no downsize.",
    labelnames=["outcome"],  # "normal" | "downsized" | "skipped_no_stress_data"
)

b2_downsize_gate_active_count = Gauge(
    "b2_downsize_gate_active_count",
    "Number of intents in the current sizing tick where the B2 downsize gate "
    "is active (log(SI) > threshold). Useful for dashboards showing real-time "
    "gate activity. Reset at start of each sizer tick.",
)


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

live_intents_received_total = Counter(
    "live_intents_received_total",
    "Approved intents received by live-execution-svc, before any gate.",
    labelnames=["environment"],
)

live_intents_blocked_total = Counter(
    "live_intents_blocked_total",
    "Approved intents blocked before exchange submit, by reason.",
    labelnames=["environment", "reason"],
)

# live_venue_real_money{venue, exchange, market_type} — 1 when that venue is
# armed for REAL funds, 0 when it is a sandbox or a mock.
#
# The single most important thing an operator can ask this platform is "am I
# trading real money right now?", and until V5-0 the only way to answer it was
# to read .env and infer. As a gauge it is dashboard-visible, alertable, and
# recorded in history — so "when did this become real?" is answerable after the
# fact rather than from memory.
live_venue_real_money = Gauge(
    "live_venue_real_money",
    "1 when this venue is armed for real funds, 0 for sandbox/mock.",
    labelnames=["venue", "exchange", "market_type"],
)

live_fills_total = Counter(
    "live_fills_total",
    "Live orders that returned from the exchange as filled.",
    labelnames=["environment"],
)

# manual_orders_total{environment, side, verdict}
#   Operator-initiated manual chart orders, by risk-engine verdict.
#   High volume or a spike in rejected verdicts warrants an operator look.
manual_orders_total = Counter(
    "manual_orders_total",
    "Operator manual chart orders, by environment, side, and risk verdict.",
    labelnames=["environment", "side", "verdict"],
)
