"""Prometheus metrics for LLM provider calls, namespaced per service.

Each service passes its own namespace, so two services in one Grafana do not
share a series, and llm-research-svc keeps the names it already published
(``llm_research_llm_requests_total`` and friends). Prometheus refuses a second
registration of a name, so collectors are created once per namespace and reused.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from prometheus_client import Counter, Histogram

_LATENCY_BUCKETS = (0.5, 1, 2, 5, 10, 20, 40, 80, 160)


@dataclass(frozen=True, slots=True)
class LLMMetrics:
    """Collectors one :class:`~platform_llm.langchain_client.LangChainClient` reports to."""

    requests: Counter
    seconds: Histogram
    tokens: Counter


@cache
def llm_metrics(namespace: str) -> LLMMetrics:
    """The LLM collectors for ``namespace`` (created on first use, then shared)."""
    return LLMMetrics(
        requests=Counter(
            f"{namespace}_llm_requests_total",
            "LLM provider calls, by backend, model and outcome (ok, invalid, refused, error).",
            ["backend", "model", "outcome"],
        ),
        seconds=Histogram(
            f"{namespace}_llm_request_seconds",
            "LLM provider call latency.",
            ["backend", "model"],
            buckets=_LATENCY_BUCKETS,
        ),
        tokens=Counter(
            f"{namespace}_llm_tokens_total",
            "LLM tokens, by kind: input (uncached), cache_read, cache_write, output.",
            ["backend", "model", "kind"],
        ),
    )
