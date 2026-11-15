"""Dead-letter-queue helper for NATS event consumers.

Philosophy
----------
Silent exception swallowing is the single most common way event-driven
trading systems lose data without anyone noticing until PnL reconciles
wrong. Every consumer should route un-parseable or un-processable events
through this helper so:

1. The raw payload is preserved for inspection/replay.
2. A structured log line is emitted (``event_dlq``) that ops can alert on.
3. A counter metric is bumped so the rate of DLQ events is visible in
   Grafana.

Transport
---------
For now the DLQ is a NATS subject (``dlq.<service>.<reason>``). Publishing
is best-effort; if NATS itself is down we still record the loss in a
structured log so the event is at least forensically recoverable. A
future pass should harden this via the transactional outbox so that
DLQ writes are durable even under broker outage.

Usage
-----

.. code-block:: python

    dlq = DeadLetterQueue(nats_bus=bus, service="feature-engine-svc")

    try:
        envelope.assert_compatible()
        payload = FeaturesComputedPayload.model_validate(envelope.payload)
    except SchemaVersionError as exc:
        await dlq.send(raw_subject=msg.subject, raw_payload=msg.data,
                       reason="schema_incompatible", error=str(exc))
        return
    except ValidationError as exc:
        await dlq.send(raw_subject=msg.subject, raw_payload=msg.data,
                       reason="payload_invalid", error=str(exc))
        return
"""

from __future__ import annotations

import base64
import json
from typing import Any, Protocol


class _NatsPublisher(Protocol):
    async def publish(self, subject: str, data: bytes) -> None: ...


class DeadLetterQueue:
    """Best-effort DLQ dispatcher backed by a NATS subject.

    Parameters
    ----------
    nats_bus:
        Object with an async ``publish(subject, data)`` method. Typically
        the service's NatsBus. May be ``None`` in tests (in which case
        DLQ writes become log-only).
    service:
        Short service name used as the second token of the subject.
    logger:
        Structured logger with ``warning`` / ``error`` methods.
    metric:
        Optional counter metric (e.g. a Prometheus Counter) that will be
        ``inc()``'d on every send. Passing ``None`` disables metrics.
    """

    def __init__(
        self,
        *,
        nats_bus: _NatsPublisher | None,
        service: str,
        logger: Any,
        metric: Any = None,
    ) -> None:
        self._nats_bus = nats_bus
        self._service = service
        self._logger = logger
        self._metric = metric

    async def send(
        self,
        *,
        raw_subject: str,
        raw_payload: bytes | dict[str, Any] | None,
        reason: str,
        error: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Record one event that could not be processed.

        ``reason`` is a short, stable taxonomy value (e.g.
        ``schema_incompatible``, ``payload_invalid``, ``handler_error``)
        that ops use for alerting.
        """
        dlq_subject = f"dlq.{self._service}.{reason}"
        # Normalise payload to bytes for downstream transport and size
        # reporting. Pre-parsed dicts are re-encoded as JSON; None becomes
        # an empty buffer. We never dump raw bytes into structured logs
        # (could be PII or noisy). We stash a base64 copy into the DLQ
        # envelope so operators can replay.
        if raw_payload is None:
            payload_bytes = b""
        elif isinstance(raw_payload, bytes):
            payload_bytes = raw_payload
        else:
            try:
                payload_bytes = json.dumps(raw_payload, default=str).encode("utf-8")
            except Exception:  # noqa: BLE001
                payload_bytes = b""
        self._logger.warning(
            "event_dlq",
            service=self._service,
            reason=reason,
            source_subject=raw_subject,
            dlq_subject=dlq_subject,
            payload_bytes=len(payload_bytes),
            error=error,
            **(extra or {}),
        )
        if self._metric is not None:
            try:
                # Prometheus Counter style: .labels(...).inc()
                if hasattr(self._metric, "labels"):
                    self._metric.labels(service=self._service, reason=reason).inc()
                else:
                    self._metric.inc()
            except Exception:  # noqa: BLE001 - metric failure must never mask DLQ
                self._logger.exception("dlq_metric_error")

        if self._nats_bus is None:
            return

        encoded = base64.b64encode(payload_bytes).decode("ascii")
        dlq_body = (
            b'{"reason":"'
            + reason.encode("utf-8")
            + b'","source_subject":"'
            + raw_subject.encode("utf-8")
            + b'","error":"'
            + error.replace('"', "'").encode("utf-8")
            + b'","payload_b64":"'
            + encoded.encode("ascii")
            + b'"}'
        )
        try:
            await self._nats_bus.publish(dlq_subject, dlq_body)
        except Exception as exc:  # noqa: BLE001
            # DLQ publish failure is serious but must not crash the
            # consumer's hot path. The structured log above already
            # recorded the loss; here we note the broker failure too.
            self._logger.error(
                "event_dlq_publish_failed",
                service=self._service,
                reason=reason,
                dlq_subject=dlq_subject,
                error=str(exc),
            )
