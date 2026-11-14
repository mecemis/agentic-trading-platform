"""NATS JetStream client wrapper for the trading platform."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import nats
from nats.aio.client import Client as NatsClient
from nats.js import JetStreamContext
from nats.js.api import ConsumerConfig, DeliverPolicy, StreamConfig

from platform_observability import get_logger

logger = get_logger(__name__)


class NatsBus:
    """Thin wrapper around NATS JetStream for event publishing and consuming.

    Reconnect behaviour
    -------------------
    The wrapper passes ``max_reconnect_attempts=-1`` to the underlying
    nats-py client so that the connection survives outages of any
    duration. With the library defaults (60 attempts × 2s wait) a
    NATS outage longer than ~120 seconds — entirely possible during a
    rolling NATS upgrade or k8s node drain — would push the client to
    the terminal ``CLOSED`` state, after which every subsequent
    publish raises ``nats: connection closed`` permanently. The
    transactional outbox dispatcher would then keep failing and
    eventually poison every event. Scenario A of the failure-injection
    drill (`scripts/drill_nats_outage.py`) exists to keep this
    invariant honest.
    """

    #: Forward to nats-py as ``max_reconnect_attempts``. ``-1`` means
    #: "never give up". Exposed as a class attribute so the test suite
    #: can verify the wiring without importing private nats-py state.
    INFINITE_RECONNECT_ATTEMPTS: int = -1

    def __init__(self) -> None:
        self._nc: NatsClient | None = None
        self._js: JetStreamContext | None = None
        # The URL we last connected to. Surfaced in lifecycle log lines so
        # operators reading a flood of disconnect/reconnect entries can
        # tell which server (when there are multiple env-bound brokers).
        self._url: str | None = None

    async def connect(self, url: str = "nats://localhost:4222") -> None:
        """Connect to NATS server and initialize JetStream context.

        Wires lifecycle callbacks for observability — every disconnect /
        reconnect / permanent-close transition is logged so an operator
        watching the structured log can correlate dispatcher errors with
        the underlying NATS state without having to read nats-py source.
        """
        self._url = url
        self._nc = await nats.connect(
            url,
            max_reconnect_attempts=self.INFINITE_RECONNECT_ATTEMPTS,
            reconnect_time_wait=2.0,
            disconnected_cb=self._on_disconnected,
            reconnected_cb=self._on_reconnected,
            closed_cb=self._on_closed,
            error_cb=self._on_error,
        )
        self._js = self._nc.jetstream()
        # Provision the shared dead-letter stream so DeadLetterQueue
        # publishes (dlq.<service>.<reason>) always have a home. Without
        # it, DLQ sends fail with "nats: no response from stream" and the
        # payload is dropped after the warning log — 12,406 events were
        # lost this way in the 2026-07-02 schema-halt incident
        # (docs/runbooks/2026-07-02-signal-chain-diagnosis.md §6).
        # Idempotent (ensure_stream falls back to update); fail-soft so a
        # JetStream permission quirk can never block a service from
        # connecting.
        try:
            await self.ensure_stream(name="DLQ", subjects=["dlq.>"], max_age=7 * 24 * 3600)
        except Exception as exc:  # noqa: BLE001 - provisioning must never block connect
            logger.warning("dlq_stream_ensure_failed", error=str(exc))
        logger.info("nats_connected", url=url)

    # ------------------------------------------------------------------
    # Lifecycle callbacks
    # ------------------------------------------------------------------
    async def _on_disconnected(self) -> None:
        """Logged when the underlying TCP connection drops.

        Distinct from :meth:`_on_closed` — disconnect is transient by
        default (nats-py will retry). Pair this with ``_on_reconnected``
        to bracket the outage window in the log.
        """
        logger.warning("nats_disconnected_transient", url=self._url)

    async def _on_reconnected(self) -> None:
        """Logged when nats-py successfully re-establishes a connection.

        This is the only positive signal that the broker is reachable
        again — the dispatcher's published-row count will follow shortly
        after as the outbox drains.
        """
        logger.info("nats_reconnected", url=self._url)

    async def _on_closed(self) -> None:
        """Logged when the connection transitions to terminal CLOSED.

        With ``max_reconnect_attempts=-1`` this should only fire on an
        explicit ``close()``/``drain()`` from us. If it fires
        unexpectedly in production it is a hard alert: every subsequent
        publish will raise ``nats: connection closed``.
        """
        logger.warning("nats_connection_closed_permanently", url=self._url)

    async def _on_error(self, exc: BaseException) -> None:
        """Logged for every protocol-level error reported by nats-py.

        Must NOT re-raise: the callback runs inside the nats-py event
        loop, and an exception here is interpreted by the library as a
        callback bug, not a transport error. Swallow + log only.
        """
        logger.warning(
            "nats_protocol_error",
            url=self._url,
            error=str(exc),
            error_type=type(exc).__name__,
        )

    async def close(self) -> None:
        """Drain and close the NATS connection."""
        if self._nc and not self._nc.is_closed:
            await self._nc.drain()
            logger.info("nats_disconnected")

    @property
    def js(self) -> JetStreamContext:
        """Return the JetStream context, raising if not connected."""
        if self._js is None:
            raise RuntimeError("NATS not connected. Call connect() first.")
        return self._js

    async def publish(
        self,
        subject: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Publish a JSON message to a NATS subject."""
        data = json.dumps(payload, default=str).encode()
        await self.js.publish(subject, data, headers=headers)
        logger.debug("nats_published", subject=subject)

    async def publish_event(self, subject: str, envelope: Any) -> None:
        """Publish an EventEnvelope (calls .model_dump() for Pydantic models)."""
        if hasattr(envelope, "model_dump"):
            data = json.dumps(envelope.model_dump(), default=str).encode()
        else:
            data = json.dumps(envelope, default=str).encode()
        await self.js.publish(subject, data)
        logger.debug("nats_event_published", subject=subject)

    async def subscribe(
        self,
        subject: str,
        durable: str,
        handler: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        stream: str | None = None,
        deliver_policy: str = "new",
    ) -> None:
        """Subscribe to a subject with a durable consumer and message handler.

        The handler receives the parsed JSON payload dict. Messages are acked
        automatically on success, nacked on failure.

        ``deliver_policy`` (only applied when the durable is being created
        for the first time; ignored on reconnect to an existing consumer):

        * ``"new"`` (default) — new consumers start at the END of the stream;
          historical messages are NOT replayed. **This is the correct default
          for our services**: replaying weeks-old intents from a stale
          strategy lineage causes phantom orders.
        * ``"all"`` — new consumers start at the beginning of the stream
          and replay every retained message that matches the filter. Useful
          for replays / debug only.
        * ``"last"`` — deliver only the last message per subject. Use for
          state-snapshot consumers.

        Surfaced 2026-05-08 by the Binance testnet activation: the
        position-sizing-intents consumer was deleted+recreated to update
        its filter from paper to live; with the prior buggy ``"last"``
        default that wasn't actually applied, nats-py's default
        ``DeliverPolicy.ALL`` kicked in and replayed weeks of stale intent
        history (incl. orders from deactivated strategies like
        momentum-btc-v1). The replay placed real orders on testnet.
        """
        # Map string to enum. Pass through to nats-py via a ConsumerConfig.
        policy_map = {
            "new": DeliverPolicy.NEW,
            "all": DeliverPolicy.ALL,
            "last": DeliverPolicy.LAST,
        }
        if deliver_policy not in policy_map:
            raise ValueError(f"Unknown deliver_policy={deliver_policy!r}; expected one of {list(policy_map)}")
        consumer_config = ConsumerConfig(
            durable_name=durable,
            deliver_policy=policy_map[deliver_policy],
        )
        # A missing stream makes nats-py fall back to subject->stream auto-discovery,
        # which returns NotFound for a LITERAL subject under a WILDCARD stream (e.g.
        # gov.kill_switch.engaged under gov.>) and silently drops the subscription
        # (this disabled the live-exec kill-switch push, 2026-07-05). Callers MUST bind
        # the stream explicitly — pass platform_events.streams.Streams.for_subject(subject).
        # platform-config cannot import platform-events (would be circular), so we can only
        # warn loudly here rather than resolve it.
        if stream is None:
            logger.warning(
                "nats_subscribe_without_explicit_stream",
                subject=subject,
                durable=durable,
                note="relying on nats-py auto-discovery; fails for a literal subject under a wildcard stream",
            )
        sub = await self.js.subscribe(
            subject,
            durable=durable,
            stream=stream,
            manual_ack=True,
            config=consumer_config,
        )

        async def _process() -> None:
            async for msg in sub.messages:
                try:
                    payload = json.loads(msg.data.decode())
                    await handler(payload)
                    await msg.ack()
                except Exception as exc:
                    logger.error("nats_handler_error", subject=subject, error=str(exc))
                    await msg.nak()

        asyncio.create_task(_process())
        logger.info("nats_subscribed", subject=subject, durable=durable)

    async def ensure_stream(self, name: str, subjects: list[str], **kwargs: Any) -> None:
        """Create or update a JetStream stream."""
        config = StreamConfig(name=name, subjects=subjects, **kwargs)
        try:
            await self.js.add_stream(config)
            logger.info("nats_stream_created", name=name)
        except Exception:
            await self.js.update_stream(config)
            logger.info("nats_stream_updated", name=name)


# Module-level singleton
_bus: NatsBus | None = None


def get_nats() -> NatsBus:
    """Return the module-level NatsBus singleton, creating it if needed."""
    global _bus
    if _bus is None:
        _bus = NatsBus()
    return _bus
