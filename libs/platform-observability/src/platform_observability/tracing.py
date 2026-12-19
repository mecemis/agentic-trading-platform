"""OpenTelemetry tracing setup + envelope ↔ OTEL context bridge.

Closes gap #6 of the production-hardening list. Provides a single
``init_tracing(service_name, ...)`` call that sets up an OTEL
TracerProvider, auto-instruments FastAPI + httpx, and exposes
helpers for bridging the platform's ``EventEnvelope.trace_id``
field to the W3C ``traceparent`` context that OTEL consumes.

Design choices
--------------
* **Opt-in.** Services call ``init_tracing(...)`` explicitly; nothing
  auto-imports or auto-instruments at module load. This keeps the
  cost (a few hundred kB of SDK + instrumentation packages) off the
  hot path for services that don't need traces.
* **OTLP HTTP exporter** is the default (``OTEL_EXPORTER_OTLP_ENDPOINT``
  env var; defaults to ``http://localhost:4318``). Console exporter
  is available via ``init_tracing(..., console=True)`` for local
  debugging without an OTLP collector.
* **NATS envelope bridge** is manual. The ``EventEnvelope.trace_id``
  field is a free-form string; OTEL's W3C traceparent expects a
  specific 32-hex-char trace-id format. The helpers here construct
  a synthetic span context from the envelope's trace_id (hashed if
  needed) so consumers can attach spans to the correct trace tree
  without forcing every producer to emit OTEL-formatted IDs.

Usage::

    from platform_observability.tracing import init_tracing

    @app.lifespan
    async def lifespan(app: FastAPI):
        init_tracing(
            service_name="risk-engine-svc",
            version="0.1.0",
            app=app,  # auto-instruments incoming HTTP
        )
        yield

    # In an event handler:
    from platform_observability.tracing import (
        bind_envelope_to_current_span,
        get_tracer,
    )

    async def handle(envelope: dict):
        bind_envelope_to_current_span(envelope)
        with get_tracer().start_as_current_span("handle_intent"):
            ...

To disable tracing entirely (e.g., in tests), simply do not call
``init_tracing``. Without the call, every helper here is a no-op.
"""

from __future__ import annotations

import hashlib
import os
from typing import TYPE_CHECKING, Any

from opentelemetry import trace
from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)

from platform_observability import get_logger

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = get_logger(__name__)

#: Set on first call to ``init_tracing`` so re-init is a no-op (typical
#: in tests + service restarts within the same process).
_initialized: bool = False


def init_tracing(
    *,
    service_name: str,
    version: str = "0.1.0",
    app: FastAPI | None = None,
    instrument_httpx: bool = True,
    console: bool = False,
    otlp_endpoint: str | None = None,
) -> None:
    """Initialise OpenTelemetry for this service.

    Idempotent: subsequent calls are no-ops so tests + service
    restarts within the same process don't double-register
    instrumentation.

    Args:
        service_name: Resource attribute identifying this service in
            the trace explorer (e.g., "risk-engine-svc").
        version: Resource attribute for service version.
        app: Optional FastAPI app to auto-instrument. When provided,
            every incoming request becomes a server-side span; the
            response status, route, and duration are recorded
            automatically.
        instrument_httpx: If True (default), auto-instrument every
            ``httpx.AsyncClient`` so outbound calls (RiskClient,
            BinanceTestnetAdapter, etc.) carry a client span and
            propagate ``traceparent`` headers downstream.
        console: If True, ALSO log every finished span to stderr.
            Useful for local debugging without an OTLP collector.
        otlp_endpoint: Override for the OTLP collector endpoint.
            Defaults to ``OTEL_EXPORTER_OTLP_ENDPOINT`` env var or
            ``http://localhost:4318/v1/traces``.
    """
    global _initialized
    if _initialized:
        logger.debug(
            "tracing_init_skipped",
            reason="already initialised",
            service_name=service_name,
        )
        return

    resource = Resource.create(
        {
            SERVICE_NAME: service_name,
            SERVICE_VERSION: version,
        }
    )
    provider = TracerProvider(resource=resource)

    endpoint = otlp_traces_endpoint(otlp_endpoint)
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    except Exception as exc:  # noqa: BLE001 — exporter setup must
        # never crash the service. A misconfigured collector should
        # degrade to "no traces" rather than "service down".
        logger.warning(
            "tracing_otlp_exporter_init_failed",
            endpoint=endpoint,
            error=str(exc),
            note="Tracing will continue without OTLP export.",
        )

    if console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)

    if app is not None:
        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "tracing_fastapi_instrument_failed",
                error=str(exc),
            )

    if instrument_httpx:
        try:
            from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

            HTTPXClientInstrumentor().instrument()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "tracing_httpx_instrument_failed",
                error=str(exc),
            )

    _initialized = True
    logger.info(
        "tracing_initialized",
        service_name=service_name,
        version=version,
        otlp_endpoint=endpoint,
        fastapi_instrumented=app is not None,
        httpx_instrumented=instrument_httpx,
    )


def otlp_traces_endpoint(override: str | None = None) -> str:
    """The OTLP/HTTP URL spans are posted to, as the OpenTelemetry spec resolves it.

    ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`` and an explicit override are used as
    given. ``OTEL_EXPORTER_OTLP_ENDPOINT`` is a base URL that ``/v1/traces`` is
    appended to; passing it unchanged posts to the collector's root, which
    answers 404 and every span is dropped. The default is localhost:4318.
    """
    if override:
        return override
    if traces := os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        return traces
    base = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "http://localhost:4318"
    return base.rstrip("/") + "/v1/traces"


def get_tracer(name: str = "platform_observability") -> trace.Tracer:
    """Return a tracer for the given instrumentation name.

    Safe to call before ``init_tracing`` — returns a no-op tracer in
    that case (OTEL's default).
    """
    return trace.get_tracer(name)


# --------------------------------------------------------------------------- #
# Envelope ↔ OTEL context bridge
# --------------------------------------------------------------------------- #
def _envelope_trace_id_to_otel(envelope_trace_id: str) -> int:
    """Map an arbitrary string trace_id to OTEL's 128-bit integer ID.

    OTEL trace IDs are 32 hex chars (128 bits). The platform's
    ``EventEnvelope.trace_id`` is a free-form string (often a UUID,
    sometimes a custom format). We hash with SHA-256 and take the
    first 128 bits — deterministic, collision-resistant for our
    scale, and forms a valid OTEL trace ID.

    UUIDv4 strings collide with their hex representation modulo
    casing, so this hashing is necessary even when the input
    "looks like" a UUID — OTEL is strict about format.
    """
    digest = hashlib.sha256(envelope_trace_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:16], byteorder="big", signed=False)


def bind_envelope_to_current_span(envelope: dict[str, Any]) -> None:
    """Attach the envelope's ``trace_id`` as a span attribute on the
    current span (if any). Cheap; safe to call when tracing is not
    initialised (no-op span ignores the attribute).

    Use this at the entry point of any NATS message handler so the
    span's attributes carry the upstream envelope's trace_id /
    causation_id / event_id, making the span discoverable by the
    same trace tree the producer started.

    Limitation: this does NOT join the OTEL trace tree across the
    NATS hop. NATS does not propagate W3C ``traceparent`` headers
    natively in this codebase; cross-service tracing relies on the
    envelope's ``trace_id`` field as the join key. A future commit
    can add a NATS publish/subscribe wrapper that injects/extracts
    a ``traceparent`` header into envelope.metadata.
    """
    span = trace.get_current_span()
    if span is None:
        return
    trace_id = envelope.get("trace_id")
    if trace_id:
        span.set_attribute("envelope.trace_id", trace_id)
    event_id = envelope.get("event_id")
    if event_id:
        span.set_attribute("envelope.event_id", event_id)
    causation_id = envelope.get("causation_id")
    if causation_id:
        span.set_attribute("envelope.causation_id", causation_id)
    event_type = envelope.get("event_type")
    if event_type:
        span.set_attribute("envelope.event_type", event_type)


def envelope_trace_context(
    envelope: dict[str, Any],
) -> trace.SpanContext | None:
    """Return a synthetic OTEL :class:`SpanContext` for the envelope's
    ``trace_id``, or None if the envelope lacks one.

    Used by callers that want to start a new span ROOTED in the
    upstream trace — e.g. a handler that wants to render its work
    inside the same trace tree as the producer. Pass the result as
    the parent context to ``Tracer.start_as_current_span``.

    The returned context is not "real" (the upstream service didn't
    actually emit it via OTEL) but it shares the same trace_id, so
    UIs that group spans by trace will render them together. The
    span_id is derived from ``event_id`` (if present) or a fresh
    random value.
    """
    raw = envelope.get("trace_id")
    if not raw:
        return None
    trace_id_int = _envelope_trace_id_to_otel(str(raw))
    event_id = envelope.get("event_id")
    if event_id:
        digest = hashlib.sha256(str(event_id).encode("utf-8")).digest()
        span_id_int = int.from_bytes(digest[:8], byteorder="big", signed=False)
    else:
        span_id_int = int.from_bytes(os.urandom(8), byteorder="big", signed=False)
    # Avoid the all-zero span/trace IDs (OTEL spec rejects them).
    if trace_id_int == 0:
        trace_id_int = 1
    if span_id_int == 0:
        span_id_int = 1
    return trace.SpanContext(
        trace_id=trace_id_int,
        span_id=span_id_int,
        is_remote=True,
        trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED),
    )


__all__ = [
    "bind_envelope_to_current_span",
    "envelope_trace_context",
    "get_tracer",
    "init_tracing",
]
