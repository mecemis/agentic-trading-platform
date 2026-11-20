"""Prometheus metrics for the news feature.

Registered on the default registry (exposed at ``/metrics`` by
``apply_standard_hardening``). Follows the platform metrics-triangle
convention: a per-cycle tick counter to alert on stalls (rate == 0), plus
outcome counters and a queue-depth gauge.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge

# Per-ingest-cycle heartbeat. Alert when the rate goes to zero (worker stalled).
news_ingest_ticks_total = Counter(
    "llm_research_news_ingest_ticks_total",
    "News ingest cycles executed, by status.",
    ["status"],
)

news_articles_ingested_total = Counter(
    "llm_research_news_articles_ingested_total",
    "New (non-duplicate) articles stored, by source.",
    ["source"],
)

news_duplicates_total = Counter(
    "llm_research_news_duplicates_total",
    "Articles skipped as duplicates (dedup_key conflict), by source.",
    ["source"],
)

news_source_errors_total = Counter(
    "llm_research_news_source_errors_total",
    "News index source fetch/parse failures.",
    ["source"],
)

news_content_fetch_total = Counter(
    "llm_research_news_content_fetch_total",
    "Article body extraction attempts, by outcome (content_status).",
    ["status"],
)

news_asset_mappings_total = Counter(
    "llm_research_news_asset_mappings_total",
    "Asset mapping edges written, by relevance.",
    ["relevance"],
)

news_analysis_total = Counter(
    "llm_research_news_analysis_total",
    "Manual AI analyses processed, by outcome.",
    ["outcome"],
)

news_analysis_queue_depth = Gauge(
    "llm_research_news_analysis_queue_depth",
    "AI analyses currently queued or running.",
)

news_calibration_labels_total = Counter(
    "llm_research_news_calibration_labels_total",
    "Analysis asset-impacts labeled with realized outcomes, by result.",
    ["result"],
)

news_analysis_brier = Gauge(
    "llm_research_news_analysis_brier",
    "Brier score of the most recently labeled directional analysis (lower = better calibrated).",
    ["horizon"],
)
