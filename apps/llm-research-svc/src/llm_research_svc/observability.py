"""Prometheus metrics for llm-research-svc.

Registered on the default registry, which ``apply_standard_hardening`` exposes
at ``/metrics``. Mirrors the platform's metrics-triangle pattern: a per-cycle
tick counter (alert on rate==0 to catch stalls) plus outcome/quality gauges.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

# Per-cycle heartbeat. Alert when the rate goes to zero (runner stalled).
ticks_total = Counter(
    "llm_research_ticks_total",
    "Research cycles executed, by status.",
    ["status"],
)

signals_total = Counter(
    "llm_research_signals_total",
    "Signals seen by the gateway, by event type and outcome.",
    ["event_type", "outcome", "drop_reason"],
)

confidence_hist = Histogram(
    "llm_research_confidence",
    "Confidence of published signals.",
    buckets=(0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0),
)

brier_gauge = Gauge(
    "llm_research_brier_score",
    "Rolling Brier score of published signals (lower = better calibrated).",
    ["event_type"],
)

llm_calls_total = Counter(
    "llm_research_llm_calls_total",
    "LLM calls, by model and outcome.",
    ["model_id", "outcome"],
)

llm_cost_usd_total = Counter(
    "llm_research_llm_cost_usd_total",
    "Estimated cumulative LLM cost in USD.",
)

source_errors_total = Counter(
    "llm_research_source_errors_total",
    "Ingestion adapter failures.",
    ["adapter"],
)


# --- LLM provider calls (llm.langchain_client) -------------------------------
llm_requests_total = Counter(
    "llm_research_llm_requests_total",
    "LLM provider calls, by backend, model and outcome (ok, invalid, refused, error).",
    ["backend", "model", "outcome"],
)

llm_request_seconds = Histogram(
    "llm_research_llm_request_seconds",
    "LLM provider call latency.",
    ["backend", "model"],
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)

llm_tokens_total = Counter(
    "llm_research_llm_tokens_total",
    "LLM tokens, by kind: input (uncached), cache_read, cache_write, output.",
    ["backend", "model", "kind"],
)
