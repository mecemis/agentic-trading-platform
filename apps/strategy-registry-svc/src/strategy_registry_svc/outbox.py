"""Strategy-registry transactional outbox bindings.

Binds this service to its outbox table ``strategies.event_outbox``
(created by Alembic migration ``0006_event_outbox``). Governance events
(``governance.strategy.promoted`` and any future registry events)
*MUST* go through this module — a direct ``bus.publish`` call would
bypass the atomic "commit strategy state + emit event" invariant and
re-introduce silent drops on publish failure.

The heavy lifting lives in :mod:`platform_events.outbox`; this file is
just a schema-bound model + a convenience dispatcher factory.
"""

from __future__ import annotations

from platform_events.outbox import (
    OutboxDispatcher,
    OutboxDispatcherConfig,
    make_outbox_model,
)

#: Schema-bound model for ``strategies.event_outbox``.
StrategyRegistryOutbox = make_outbox_model(
    schema="strategies",
    tablename="event_outbox",
    class_name="StrategyRegistryOutbox",
)


def build_dispatcher(
    bus: object,
    *,
    config: OutboxDispatcherConfig | None = None,
) -> OutboxDispatcher:
    """Return a dispatcher bound to the strategy-registry outbox.

    Not started — caller invokes ``await dispatcher.start()`` and
    ``await dispatcher.stop()`` during service lifecycle.
    """
    return OutboxDispatcher(
        model=StrategyRegistryOutbox,
        bus=bus,
        config=config,
        name="strategies.event_outbox",
    )


__all__ = ["StrategyRegistryOutbox", "build_dispatcher"]
