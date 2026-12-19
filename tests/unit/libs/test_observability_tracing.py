"""Unit tests for :mod:`platform_observability.tracing`.

Validates the OTEL setup helpers + the envelope-trace-id-to-OTEL-
SpanContext bridge. Real OTLP export is mocked out — these tests
verify the wiring contracts only.
"""

from __future__ import annotations

import pytest
from opentelemetry import trace

from platform_observability.tracing import (
    _envelope_trace_id_to_otel,
    bind_envelope_to_current_span,
    envelope_trace_context,
    get_tracer,
)


@pytest.mark.unit
class TestEnvelopeTraceIdMapping:
    def test_deterministic(self) -> None:
        """Mapping the same envelope trace_id yields the same OTEL
        trace ID — required so spans from the same producer trace
        group together."""
        a = _envelope_trace_id_to_otel("trace-123")
        b = _envelope_trace_id_to_otel("trace-123")
        assert a == b

    def test_distinct_inputs_yield_distinct_ids(self) -> None:
        """Different envelopes must map to different OTEL traces.
        SHA-256 collision-resistance makes this overwhelmingly true."""
        a = _envelope_trace_id_to_otel("trace-aaa")
        b = _envelope_trace_id_to_otel("trace-bbb")
        assert a != b

    def test_returns_valid_otel_id_range(self) -> None:
        """OTEL trace IDs are 128-bit unsigned integers (must be > 0)."""
        result = _envelope_trace_id_to_otel("any")
        assert 0 < result < 2**128


@pytest.mark.unit
class TestEnvelopeTraceContext:
    def test_returns_none_for_empty_envelope(self) -> None:
        assert envelope_trace_context({}) is None

    def test_returns_none_for_missing_trace_id(self) -> None:
        assert envelope_trace_context({"event_type": "x"}) is None

    def test_builds_span_context_from_trace_id(self) -> None:
        ctx = envelope_trace_context({"trace_id": "trace-abc", "event_id": "event-def"})
        assert ctx is not None
        assert isinstance(ctx, trace.SpanContext)
        assert ctx.is_remote is True
        assert ctx.trace_flags.sampled is True
        # Trace ID must be the deterministic hash of "trace-abc".
        expected = _envelope_trace_id_to_otel("trace-abc")
        assert ctx.trace_id == expected

    def test_uses_random_span_id_when_event_id_missing(self) -> None:
        """Two calls without event_id produce different span IDs (the
        trace IDs are still equal, since trace_id is the same)."""
        a = envelope_trace_context({"trace_id": "trace-x"})
        b = envelope_trace_context({"trace_id": "trace-x"})
        assert a is not None
        assert b is not None
        assert a.trace_id == b.trace_id
        # Random span IDs — overwhelmingly unlikely to collide.
        assert a.span_id != b.span_id

    def test_avoids_zero_trace_id(self) -> None:
        """OTEL spec rejects trace_id=0. The mapping must never
        produce it. Hard to construct a string that hashes to all
        zeros; just verify the invariant holds for our inputs."""
        for s in ["", "0", "trace-0", "x" * 100]:
            ctx = envelope_trace_context({"trace_id": s, "event_id": "e"})
            if ctx is not None:
                assert ctx.trace_id != 0
                assert ctx.span_id != 0


@pytest.mark.unit
class TestBindEnvelopeToCurrentSpan:
    def test_no_op_outside_span(self) -> None:
        """Outside an active span, bind_* must not raise. OTEL's
        no-op default tracer makes this safe."""
        bind_envelope_to_current_span({"trace_id": "trace-x", "event_id": "ev-1"})

    def test_records_envelope_attributes_on_active_span(self) -> None:
        """Inside an active span, bind_* attaches the envelope's
        identifiers as span attributes. This is what makes a
        per-handler span discoverable in the trace tree."""
        tracer = get_tracer()
        with tracer.start_as_current_span("test-span"):
            bind_envelope_to_current_span(
                {
                    "trace_id": "trace-xyz",
                    "event_id": "evt-1",
                    "causation_id": "evt-0",
                    "event_type": "intent.approved",
                }
            )
            # We can't easily inspect the span attributes without a
            # custom processor — but the call must not raise. The
            # actual attribute presence is verified by integration
            # tests against a real OTEL collector (out of scope for
            # this unit test).


@pytest.mark.unit
class TestGetTracer:
    def test_returns_a_tracer(self) -> None:
        tracer = get_tracer("test")
        assert tracer is not None
        # It supports start_as_current_span — that's the whole API
        # surface our callers use.
        assert hasattr(tracer, "start_as_current_span")


@pytest.mark.parametrize(
    ("env", "override", "expected"),
    [
        ({}, None, "http://localhost:4318/v1/traces"),
        # the spec's base URL: the signal path is appended
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318"}, None, "http://collector:4318/v1/traces"),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318/"}, None, "http://collector:4318/v1/traces"),
        # the per-signal variable and an explicit override are used as given
        ({"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://c:4318/custom"}, None, "http://c:4318/custom"),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318"}, "http://x:1/v1/traces", "http://x:1/v1/traces"),
    ],
)
def test_the_otlp_traces_endpoint_follows_the_spec(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], override: str | None, expected: str
) -> None:
    from platform_observability.tracing import otlp_traces_endpoint

    for name in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert otlp_traces_endpoint(override) == expected
