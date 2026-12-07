"""Platform observability: structured logging, metrics, tracing, and health."""

# Cycle note: health imports platform_config, whose nats_client needs
# get_logger. nats_client imports it from platform_observability.logging (the
# submodule), so import order here does not matter;
# tests/unit/libs/test_import_cycle.py guards it in a fresh interpreter.
from platform_observability.correlation import (
    CORRELATION_HEADER,
    CorrelationIdMiddleware,
    bind_correlation_id,
    bind_to_outgoing_headers,
    clear_correlation_id,
    get_correlation_id,
)
from platform_observability.health import (
    HealthCheckResult,
    HealthRegistry,
    register_health_endpoints,
    register_metrics_endpoint,
)
from platform_observability.logging import get_logger, setup_logging
from platform_observability.metrics import setup_metrics

__all__ = [
    "CORRELATION_HEADER",
    "CorrelationIdMiddleware",
    "HealthCheckResult",
    "HealthRegistry",
    "bind_correlation_id",
    "bind_to_outgoing_headers",
    "clear_correlation_id",
    "get_correlation_id",
    "get_logger",
    "register_health_endpoints",
    "register_metrics_endpoint",
    "setup_logging",
    "setup_metrics",
]
