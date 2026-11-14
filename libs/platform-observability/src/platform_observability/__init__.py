"""Platform observability: structured logging, metrics, tracing, and health."""

# IMPORTANT: ``get_logger`` MUST be imported BEFORE ``health`` (and anything
# else that pulls in ``platform_config``). The dependency chain is:
#
#     platform_observability/__init__ -> health -> platform_config ->
#         platform_config/nats_client -> platform_observability.get_logger
#
# If ``health`` imports first, ``platform_observability`` is partially
# initialised when ``nats_client`` tries to grab ``get_logger`` and we hit
# ``ImportError: cannot import name 'get_logger' from partially initialized
# module``. Ordering ``logging`` first means ``get_logger`` is already bound
# by the time the cycle traverses back here.
#
# This bug only surfaces when a service's first ``platform_observability``
# import precedes its first ``platform_config`` import (the regime-agent
# import shape). Other services that import ``platform_config`` first
# (e.g. ``from platform_config import get_clock``) don't trigger it.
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
