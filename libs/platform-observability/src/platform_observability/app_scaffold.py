"""Shared FastAPI hardening scaffold.

This module exists so every service can opt into the same production
posture with one call: correlation IDs, a rate limiter, HTTP metrics
(requests + duration + auth failures), and the standard ``/health`` /
``/ready`` / ``/startup`` endpoints.

Keeping the logic here — instead of copy-pasting into every
``main.py`` — is what makes the "Tier 1" verification line defensible
across 20 services. A bug found in this file is a one-line fix that
upgrades every service, not twenty.

Usage::

    app = FastAPI(...)
    registry = apply_standard_hardening(
        app,
        service_name="evaluation-svc",
        version="0.1.0",
        rate_limit_requests=120,
        rate_limit_window_seconds=60.0,
        redis=my_redis_client,  # optional — enables distributed rate limit
    )
    registry.register_readiness(my_nats_check)
    registry.register_startup(my_clock_check)
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse, Response

from platform_config import get_clock
from platform_observability.correlation import CorrelationIdMiddleware
from platform_observability.health import (
    HealthCheckResult,
    HealthRegistry,
    register_health_endpoints,
    register_metrics_endpoint,
)
from platform_observability.metrics import (
    auth_failures_total,
    http_request_duration_seconds,
    http_requests_total,
)

if TYPE_CHECKING:
    from redis import asyncio as aioredis

# Paths that must bypass the rate limiter. Health and metrics probes
# must never fail for policy reasons — if they're throttled, an ops
# outage becomes a self-inflicted one.
_UNMETERED_PATHS = frozenset({"/health", "/ready", "/startup", "/metrics"})


def apply_standard_hardening(
    app: FastAPI,
    *,
    service_name: str,
    version: str,
    rate_limit_requests: int,
    rate_limit_window_seconds: float,
    unmetered_paths: Iterable[str] | None = None,
    redis: aioredis.Redis | None = None,
    enable_tracing: bool = False,
    tracing_console: bool = False,
) -> HealthRegistry:
    """Install correlation, rate-limit, metrics, and health endpoints.

    Returns the ``HealthRegistry`` so callers can register additional
    readiness/startup checks.

    Rate-limit backend
    ------------------
    * If ``redis`` is provided → distributed rate limit via
      :class:`RedisRateLimiter`. Multi-replica deployments MUST pass
      a Redis client here; otherwise each replica enforces its own
      copy of the limit and a caller can multiply their effective
      rate by the replica count.
    * If ``redis`` is None → in-process :class:`InMemoryRateLimiter`.
      Fine for single-replica or where per-replica enforcement is
      intentional.
    """
    from platform_security import (
        InMemoryRateLimiter,
        RateLimitExceeded,
        RedisRateLimiter,
    )

    extra = frozenset(unmetered_paths) if unmetered_paths else frozenset()
    skipped = extra | _UNMETERED_PATHS

    # Correlation middleware must run before anything that logs inside
    # the request pipeline — otherwise logs lose their trace id.
    app.add_middleware(CorrelationIdMiddleware)

    # OpenTelemetry initialisation is opt-in. When enabled, every
    # incoming request becomes a server-side span and every outbound
    # ``httpx.AsyncClient`` call carries a client span +
    # ``traceparent`` header for downstream propagation. The OTLP
    # endpoint is read from ``OTEL_EXPORTER_OTLP_ENDPOINT`` (default
    # ``http://localhost:4318``). Console export is also available
    # for local debugging via ``tracing_console=True``.
    if enable_tracing:
        from platform_observability.tracing import init_tracing

        init_tracing(
            service_name=service_name,
            version=version,
            app=app,
            instrument_httpx=True,
            console=tracing_console,
        )

    if redis is not None:
        limiter_async = RedisRateLimiter(
            redis=redis,
            limit=rate_limit_requests,
            window_seconds=rate_limit_window_seconds,
            key_prefix=f"ratelimit:{service_name}",
            fail_open=True,
        )

        async def _check_limit(client_ip: str) -> None:
            await limiter_async.check(client_ip)
    else:
        limiter_sync = InMemoryRateLimiter(
            limit=rate_limit_requests,
            window_seconds=rate_limit_window_seconds,
        )

        async def _check_limit(client_ip: str) -> None:  # noqa: ARG001
            limiter_sync.check(client_ip)

    @app.middleware("http")
    async def _rate_limit_and_metrics(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if path in skipped:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        try:
            await _check_limit(client_ip)
        except RateLimitExceeded:
            auth_failures_total.labels(service=service_name, reason="rate_limited").inc()
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded"},
            )

        start = get_clock().now().timestamp()
        response = await call_next(request)
        duration = get_clock().now().timestamp() - start

        http_requests_total.labels(
            service=service_name,
            method=request.method,
            path=path,
            status=str(response.status_code),
        ).inc()
        http_request_duration_seconds.labels(
            service=service_name,
            method=request.method,
            path=path,
        ).observe(duration)
        return response

    registry = HealthRegistry(service_name=service_name, version=version)

    async def _check_clock() -> HealthCheckResult:
        # Proves the clock abstraction is wired — a failure here means
        # platform_config was never initialised.
        get_clock().now()
        return HealthCheckResult(name="clock", status="ok")

    registry.register_readiness(_check_clock)
    registry.register_startup(_check_clock)
    register_health_endpoints(app, registry)
    register_metrics_endpoint(app)

    return registry
