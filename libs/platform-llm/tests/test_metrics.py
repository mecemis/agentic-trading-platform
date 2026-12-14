"""LLM metrics are namespaced per service: same names for llm-research, new ones for others."""

from __future__ import annotations

import pytest
from platform_llm.metrics import llm_metrics
from prometheus_client import REGISTRY

pytestmark = pytest.mark.unit


def test_a_namespace_keeps_the_existing_metric_names() -> None:
    # Arrange / Act
    metrics = llm_metrics("llm_research")

    # Assert: the names the docs and dashboards already use
    assert metrics.requests._name == "llm_research_llm_requests"
    assert metrics.seconds._name == "llm_research_llm_request_seconds"
    assert metrics.tokens._name == "llm_research_llm_tokens"


def test_the_same_namespace_returns_the_same_collectors() -> None:
    # Prometheus refuses a second registration of a name; asking twice must not try.
    assert llm_metrics("platform_llm_test_same") is llm_metrics("platform_llm_test_same")


def test_another_namespace_counts_separately() -> None:
    # Arrange
    first = llm_metrics("platform_llm_test_a")
    second = llm_metrics("platform_llm_test_b")

    # Act
    first.requests.labels(backend="b", model="m", outcome="ok").inc()

    # Assert
    labels = {"backend": "b", "model": "m", "outcome": "ok"}
    assert REGISTRY.get_sample_value("platform_llm_test_a_llm_requests_total", labels) == 1.0
    assert REGISTRY.get_sample_value("platform_llm_test_b_llm_requests_total", labels) is None
    assert second is not first
