"""Paper-execution transactional outbox bindings.

Binds this service to its outbox table ``trading.paper_event_outbox``
(created by Alembic migration ``0006_event_outbox``). The model and
helpers in this module are the *only* path by which paper-execution
events reach NATS when the durable Postgres store is in use — a direct
``bus.publish`` call bypasses the outbox guarantee and MUST NOT be
introduced.

The heavy lifting (polling, ``SKIP LOCKED`` claim loop, retry +
exponential backoff, poison handling) lives in
:mod:`platform_events.outbox`. This file just wires the shared
dispatcher to our schema-bound model and exposes a convenience factory
used by :class:`paper_execution_svc.service.PaperExecutionService`.
"""

from __future__ import annotations

from platform_events.outbox import (
    OutboxDispatcher,
    OutboxDispatcherConfig,
    make_outbox_model,
)

# Schema-bound model for ``trading.paper_event_outbox``. The migration
# ``0006_event_outbox`` MUST match this declaration column-for-column;
# drift surfaces as a runtime error on the first insert.
PaperEventOutbox = make_outbox_model(
    schema="trading",
    tablename="paper_event_outbox",
    class_name="PaperEventOutbox",
)


def build_dispatcher(
    bus: object,
    *,
    config: OutboxDispatcherConfig | None = None,
) -> OutboxDispatcher:
    """Return a dispatcher bound to the paper-execution outbox.

    The returned dispatcher is not started. Callers are responsible for
    ``await dispatcher.start()`` on service startup and
    ``await dispatcher.stop()`` on shutdown.
    """
    return OutboxDispatcher(
        model=PaperEventOutbox,
        bus=bus,
        config=config,
        name="trading.paper_event_outbox",
    )


__all__ = ["PaperEventOutbox", "build_dispatcher"]
