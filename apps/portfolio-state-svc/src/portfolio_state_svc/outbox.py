"""Portfolio-state transactional outbox bindings.

Binds this service to its outbox table ``portfolio.event_outbox``
(created by Alembic migration ``0006_event_outbox``). Portfolio analytics
events (``portfolio.analytics.updated`` and any future portfolio-level
events) *MUST* go through this module — a direct ``bus.publish`` call
would bypass the atomic "commit snapshot + emit analytics" invariant
and re-introduce the silent-drop failure the outbox was added to fix.

Position and balance upserts driven by upstream events (those arrive
from paper-execution-svc, which already has its own outbox) are NOT
re-emitted here. Re-emitting would double-count — the upstream outbox
is the authoritative source for those subjects.

The heavy lifting lives in :mod:`platform_events.outbox`; this module
is just a schema-bound model + a convenience dispatcher factory.
"""

from __future__ import annotations

from platform_events.outbox import (
    OutboxDispatcher,
    OutboxDispatcherConfig,
    make_outbox_model,
)

#: Schema-bound model for ``portfolio.event_outbox``.
PortfolioEventOutbox = make_outbox_model(
    schema="portfolio",
    tablename="event_outbox",
    class_name="PortfolioEventOutbox",
)


def build_dispatcher(
    bus: object,
    *,
    config: OutboxDispatcherConfig | None = None,
) -> OutboxDispatcher:
    """Return a dispatcher bound to the portfolio-state outbox.

    Not started — caller invokes ``await dispatcher.start()`` and
    ``await dispatcher.stop()`` during service lifecycle.
    """
    return OutboxDispatcher(
        model=PortfolioEventOutbox,
        bus=bus,
        config=config,
        name="portfolio.event_outbox",
    )


__all__ = ["PortfolioEventOutbox", "build_dispatcher"]
