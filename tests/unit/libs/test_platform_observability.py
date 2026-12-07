"""Unit tests for platform-observability correlation + health."""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_observability import (
    CORRELATION_HEADER,
    CorrelationIdMiddleware,
    HealthCheckResult,
    HealthRegistry,
    bind_to_outgoing_headers,
    get_correlation_id,
    register_health_endpoints,
    register_metrics_endpoint,
)

# ---------------------------------------------------------------------------
# Correlation
# ---------------------------------------------------------------------------


@pytest.fixture
def app_with_correlation() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/echo")
    async def echo():
        return {"cid": get_correlation_id()}

    return app


class TestCorrelation:
    def test_generates_id_if_missing(self, app_with_correlation: FastAPI) -> None:
        with TestClient(app_with_correlation) as client:
            r = client.get("/echo")
            assert r.status_code == 200
            cid = r.headers.get(CORRELATION_HEADER)
            assert cid
            # Response body should include the same ID that was bound.
            assert r.json()["cid"] == cid

    def test_preserves_incoming_id(self, app_with_correlation: FastAPI) -> None:
        with TestClient(app_with_correlation) as client:
            r = client.get("/echo", headers={CORRELATION_HEADER: "abc-123"})
            assert r.headers[CORRELATION_HEADER] == "abc-123"
            assert r.json()["cid"] == "abc-123"

    def test_bind_to_outgoing_headers_without_context(self) -> None:
        # Outside a request, no correlation ID is bound — helper is a no-op copy.
        result = bind_to_outgoing_headers({"X-Foo": "bar"})
        assert result == {"X-Foo": "bar"}


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


class TestHealth:
    def test_health_endpoint_ok(self) -> None:
        app = FastAPI()
        reg = HealthRegistry(service_name="svc-x", version="1.2.3")
        register_health_endpoints(app, reg)

        with TestClient(app) as client:
            r = client.get("/health")
            assert r.status_code == 200
            assert r.json()["service"] == "svc-x"
            assert r.json()["version"] == "1.2.3"

    def test_health_reports_a_stable_start_time(self) -> None:
        # Uptime on the ops page is derived from this; it must not move per call.
        app = FastAPI()
        register_health_endpoints(app, HealthRegistry(service_name="svc-x"))

        with TestClient(app) as client:
            first = client.get("/health").json()
            second = client.get("/health").json()

        assert first["started_at"] == second["started_at"]
        assert datetime.fromisoformat(first["started_at"]) <= datetime.fromisoformat(second["timestamp"])

    def test_ready_passes_with_ok_check(self) -> None:
        app = FastAPI()
        reg = HealthRegistry(service_name="svc-x")

        async def _check() -> HealthCheckResult:
            return HealthCheckResult(name="db", status="ok")

        reg.register_readiness(_check)
        register_health_endpoints(app, reg)

        with TestClient(app) as client:
            r = client.get("/ready")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"
            assert r.json()["checks"][0]["name"] == "db"

    def test_ready_fails_with_failing_check(self) -> None:
        app = FastAPI()
        reg = HealthRegistry(service_name="svc-x")

        async def _bad() -> HealthCheckResult:
            return HealthCheckResult(name="nats", status="failing", detail="not connected")

        reg.register_readiness(_bad)
        register_health_endpoints(app, reg)

        with TestClient(app) as client:
            r = client.get("/ready")
            assert r.status_code == 503
            assert r.json()["status"] == "failing"

    def test_ready_catches_check_exception(self) -> None:
        app = FastAPI()
        reg = HealthRegistry(service_name="svc-x")

        async def _raises() -> HealthCheckResult:
            raise RuntimeError("boom")

        reg.register_readiness(_raises)
        register_health_endpoints(app, reg)

        with TestClient(app) as client:
            r = client.get("/ready")
            assert r.status_code == 503


# ---------------------------------------------------------------------------
# Metrics endpoint
# ---------------------------------------------------------------------------


class TestMetricsEndpoint:
    """``/metrics`` exposes the prometheus_client default REGISTRY in
    Prometheus exposition format. Pin the contract: status 200, content
    type matches what Prometheus expects, body contains at least one
    pre-defined trading metric."""

    def test_metrics_endpoint_serves_prometheus_format(self) -> None:
        app = FastAPI()
        register_metrics_endpoint(app)

        with TestClient(app) as client:
            r = client.get("/metrics")
            assert r.status_code == 200
            # Prometheus content type is the CONTENT_TYPE_LATEST constant
            # from prometheus_client. Different versions return slightly
            # different strings (0.0.4 vs 1.0.0); we just check the family.
            ct = r.headers["content-type"]
            assert ct.startswith("text/plain")
            assert "version=" in ct

    def test_metrics_endpoint_emits_predefined_metric_names(self) -> None:
        """Pre-defined trading metrics from ``platform_observability.metrics``
        register against the default REGISTRY at import time. The endpoint
        body should expose them by name even before any sample is recorded."""
        app = FastAPI()
        register_metrics_endpoint(app)

        with TestClient(app) as client:
            body = client.get("/metrics").text
            # A few well-known metric families that should always be present.
            for name in (
                "http_requests_total",
                "signal_chain_latency_seconds",
                "risk_check_duration_seconds",
            ):
                assert name in body, f"expected {name} in /metrics body"
