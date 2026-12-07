"""Standard health, readiness, and liveness endpoints.

Every service should mount these via ``register_health_endpoints`` so
that orchestrators (Kubernetes, docker-compose) have a consistent way
to probe service state. The three endpoints map to distinct concerns:

  - ``/health`` — cheap liveness check; returns 200 if the process is up.
  - ``/ready``  — readiness; checks every registered dependency. A single
    failing check returns 503 so the load balancer stops routing traffic.
  - ``/startup`` — startup probe; like ``/ready`` but tuned for the initial
    bootstrap window where dependencies may still be warming up.

Dependency checks are plain callables returning ``HealthCheckResult``. They
must be fast (<500ms) and must never block — if the check needs to call out
to a remote service, time-bound it aggressively and fail closed.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import FastAPI, status
from fastapi.responses import JSONResponse

from platform_config import get_clock

HealthStatus = Literal["ok", "degraded", "failing"]


@dataclass(frozen=True)
class HealthCheckResult:
    """Outcome of one dependency check."""

    name: str
    status: HealthStatus
    detail: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


HealthCheckFn = Callable[[], Awaitable[HealthCheckResult]]


@dataclass
class HealthRegistry:
    """Registry of async health check callables keyed by name."""

    service_name: str
    version: str = "0.1.0"
    _readiness_checks: list[HealthCheckFn] = field(default_factory=list)
    _startup_checks: list[HealthCheckFn] = field(default_factory=list)

    def register_readiness(self, check: HealthCheckFn) -> None:
        self._readiness_checks.append(check)

    def register_startup(self, check: HealthCheckFn) -> None:
        self._startup_checks.append(check)

    async def _run(self, checks: list[HealthCheckFn]) -> tuple[HealthStatus, list[dict[str, Any]]]:
        results: list[HealthCheckResult] = []
        for check in checks:
            try:
                results.append(await check())
            except Exception as e:  # noqa: BLE001 - health must never propagate
                results.append(
                    HealthCheckResult(
                        name=getattr(check, "__name__", "anonymous"),
                        status="failing",
                        detail=f"{type(e).__name__}: {e}",
                    )
                )
        statuses = {r.status for r in results}
        if "failing" in statuses:
            overall: HealthStatus = "failing"
        elif "degraded" in statuses:
            overall = "degraded"
        else:
            overall = "ok"
        return overall, [
            {
                "name": r.name,
                "status": r.status,
                "detail": r.detail,
                "metadata": r.metadata,
            }
            for r in results
        ]


def register_metrics_endpoint(app: FastAPI) -> None:
    """Attach a Prometheus-format ``/metrics`` endpoint to ``app``.

    The endpoint exposes the default ``prometheus_client`` REGISTRY,
    which all the pre-defined trading metrics in
    :mod:`platform_observability.metrics` register against by default.
    The HTTP middleware in :func:`apply_standard_hardening` continues
    to populate ``http_requests_total`` etc. from this registry.

    Why FastAPI route, not :func:`prometheus_client.start_http_server`:
    the latter binds a separate HTTP server on a configurable port;
    running 15 services on one host with each binding port 9090 (or
    needing a separate port per service) is operationally noisy. A
    FastAPI route shares the existing service port and just exposes
    ``GET /metrics`` to whatever scraper can reach it.
    """
    from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
    from starlette.responses import Response

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(
            content=generate_latest(REGISTRY),
            media_type=CONTENT_TYPE_LATEST,
        )


def register_health_endpoints(
    app: FastAPI,
    registry: HealthRegistry,
) -> None:
    """Attach ``/health``, ``/ready``, and ``/startup`` to ``app``."""
    # Registration happens while the app is built, i.e. at process start, so
    # this is the process's start time; readers derive uptime from it.
    started_at = get_clock().now().isoformat()

    @app.get("/health", include_in_schema=False)
    async def liveness() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": registry.service_name,
            "version": registry.version,
            "started_at": started_at,
            "timestamp": get_clock().now().isoformat(),
        }

    @app.get("/ready", include_in_schema=False)
    async def readiness() -> JSONResponse:
        overall, checks = await registry._run(registry._readiness_checks)
        code = status.HTTP_200_OK if overall == "ok" else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=code,
            content={
                "status": overall,
                "service": registry.service_name,
                "checks": checks,
                "timestamp": get_clock().now().isoformat(),
            },
        )

    @app.get("/startup", include_in_schema=False)
    async def startup() -> JSONResponse:
        overall, checks = await registry._run(registry._startup_checks)
        code = status.HTTP_200_OK if overall == "ok" else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=code,
            content={
                "status": overall,
                "service": registry.service_name,
                "checks": checks,
                "timestamp": get_clock().now().isoformat(),
            },
        )
