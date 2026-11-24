# Transactional Outbox

## Problem

Every event-producing service in this platform has the same two-step
commit to perform:

1. **Change business state in Postgres** — create an order, promote a
   strategy, save an analytics snapshot.
2. **Publish an event to NATS** — so downstream services and agents
   learn about the state change.

Without coordination these two steps fail independently. A crash (or a
NATS broker hiccup) between commit and publish is a *silent drop*:
Postgres says the state changed and downstream services never hear about
it.

This document describes the transactional outbox pattern we use to
eliminate silent drops on the critical paths and the three services that
use it.

## Design

Each service that produces events owns its own outbox table inside the
same Postgres schema as its business state. The baseline migration
creates three of them with identical shape:

| Service                 | Schema      | Table                |
|-------------------------|-------------|----------------------|
| paper-execution-svc     | `trading`   | `paper_event_outbox` |
| strategy-registry-svc   | `strategies`| `event_outbox`       |
| portfolio-state-svc     | `portfolio` | `event_outbox`       |

Because the schema shape is uniform, they share a single dispatcher
implementation that lives in `libs/platform-events/src/platform_events/outbox.py`.

### Producer side

Producers *MUST* enqueue the event in the same SQLAlchemy session that
mutates business state — that is the entire invariant:

```python
async with get_session() as session:
    session.add(order)  # business state
    enqueue_events(session, PaperEventOutbox, [event])  # outbox row
    # `async with` exit commits both atomically.
```

A direct `bus.publish(...)` call from inside a producer bypasses the
outbox and MUST NOT be introduced. The module docstrings on each
service's `outbox.py` repeat this rule so it shows up in diff review.

### Dispatcher side

`OutboxDispatcher` is a long-running asyncio task started on service
lifespan. Every `poll_interval_s` it claims a batch of pending rows
with:

```sql
SELECT ... FROM <outbox>
WHERE status = 'pending'
  AND next_attempt_at <= now()
ORDER BY created_at, id
LIMIT :batch_size
FOR UPDATE SKIP LOCKED;
```

`SKIP LOCKED` means several dispatcher replicas can drain the same
outbox safely — they just pick up different rows. Within a single
replica we keep one poll loop; parallelism at this layer would multiply
NATS connection fan-out without adding throughput for typical event
rates.

For each claimed row the dispatcher calls `bus.publish(subject,
envelope)`. On success the row flips to `published` with
`published_at = now()` and the claim transaction commits. On failure
the row stays `pending`, `attempt_count` increments, `last_error` is
recorded (truncated to 1000 chars), and `next_attempt_at` is pushed
forward with exponential backoff plus ±20% jitter.

After `max_attempts` failed publishes the row moves to `poison`. It is
NOT deleted — keeping poison rows in the table is deliberate so they
remain forensically recoverable and countable in monitoring.

### Delivery semantics

- **At-least-once.** A crash between NATS publish-succeeded and the
  status-update commit causes the row to be re-published on restart.
  Consumers MUST dedupe on `envelope.event_id`. Every NATS consumer
  we have today already does, via `IdempotencyStore.reserve`.
- **In-order within an aggregate**, provided the producer enqueues in
  that order (the dispatcher preserves insertion order within a batch
  by ordering on `created_at, id`). Across aggregates, ordering is
  best-effort.
- **No silent drops.** Every publish attempt is logged; failed rows
  are visible in the table and counted by Prometheus.

## Coverage

### paper-execution-svc ✅

Events protected by the outbox:

- `order.created`
- `order.filled`
- `position.updated`
- `balance.updated`

Wiring: `PaperPositionManager.create_pending_order` and
`apply_fill_to_order` take an `outbox_events` / `build_events`
parameter and enqueue inside the same session as the order / fill
mutation. The service builds the envelopes before or inside the store
call so they commit with the state change.

The in-memory `InMemoryPaperPositionManager` (used in unit tests and
for the non-durable mode) accepts the same parameters but ignores
them — callers still get a live bus via `_publish_events_directly`.
This keeps the Protocol uniform.

### strategy-registry-svc ✅

Events protected by the outbox:

- `governance.strategy.promoted` (on promote *and* retire — retirement
  is a terminal lineage transition and downstream services must learn
  about it, so it emits the same event with `to_stage="retired"`).

Wiring: `StrategyRegistryService` takes its `AsyncSession` by
constructor injection from the route layer, so promote / retire can
enqueue inline:

```python
enqueue_events(self._session, StrategyRegistryOutbox, [event])
```

### portfolio-state-svc ✅

Events protected by the outbox:

- `portfolio.analytics.updated`

Wiring: the `_analytics_loop` used to call `bus.publish_event(...)`
inside a `try/except` that silently swallowed failures, and to save
the matching snapshot in a *separate* session (two commits, no
atomicity). Both are now merged into `_persist_analytics`, which
opens a single session, adds the `PortfolioSnapshot`, and calls
`enqueue_events(...)` before the `async with` exit commits.

Downstream position/balance upserts (`_handle_position_event`,
`_handle_balance_event`) are deliberately NOT re-emitted — they
arrive from paper-execution-svc's outbox, which is already the
authoritative source for those subjects.

## Services that publish directly

- **market-data-svc** — publishes ticks/candles at very high rate.
  The outbox's write-amplification (one INSERT per event) would add
  meaningful DB load; market data is already best-effort (a missed
  candle is reconstructed on reconnect) so the silent-drop risk is
  small. We keep the direct publish here.
- **risk-engine-svc** — synchronous, reply-over-request pattern, no
  fire-and-forget publish.
- **llm-research-svc** — advisory output on its own subjects; nothing in
  the execution path consumes it, and a lost analysis is recomputed on
  request.

## Operational notes

- **Monitoring.** The `outbox_published`, `outbox_publish_failed_scheduled_retry`,
  and `outbox_poisoned` structured log events are the hook points.
  A Prometheus counter keyed by `(dispatcher, status)` would be a
  three-line change to `_record_failure` and the happy path in
  `drain_once`.
- **Poison rows.** Grafana panel: "outbox rows in poison status, by
  dispatcher". A non-zero value should alert. Triage
  via `SELECT * FROM <schema>.<outbox> WHERE status='poison' ORDER BY
  last_attempt_at DESC LIMIT 20;`.
- **Table growth.** Published rows accumulate. We want a daily cron
  that deletes `status='published' AND published_at < now() - interval
  '7 days'` per outbox. This is not implemented yet.
- **Back-pressure.** If a broker outage persists longer than the
  dispatcher's retry horizon (`max_attempts` × cumulative backoff ≈
  17 minutes), rows poison. They stay in the table; after the broker
  recovers an operator can `UPDATE status='pending', attempt_count=0,
  next_attempt_at=now()` to replay.

## Tests

Unit tests at `tests/unit/libs/test_outbox.py` cover the pure parts:
DTO immutability, status-enum values, failure accounting (retry,
backoff, poison), publish-exception containment, lifecycle
idempotency.

Integration tests at `tests/integration/platform_events/test_outbox.py`
cover the Postgres-dependent behaviour: atomic enqueue commit, claim
query semantics, retry schedule, poisoning, and `SKIP LOCKED`
isolation between parallel dispatchers.

Existing service durability tests at
`tests/integration/paper_execution_svc/test_paper_execution_durability.py`
prove that the outbox does not regress paper-execution's state
persistence contract across engine recycles.
