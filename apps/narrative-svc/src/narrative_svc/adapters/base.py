"""Source adapter contract (source-agnostic).

Every data source — free or paid — implements this. Adapters take an injected
async HTTP client (so tests use httpx.MockTransport) and a ``now`` timestamp (so
ingested_at is deterministic and the production runner passes get_clock().now(),
honouring the platform wall-clock ban).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from narrative_svc.models import Observation


class SourceAdapter(Protocol):
    name: str
    cost_tier: str  # "free" | "paid"

    async def fetch(self, now: datetime) -> list[Observation]: ...


def slugify(name: str) -> str:
    return "-".join(name.lower().split())


def build_observations(
    *,
    source: str,
    entity_type: str,
    entity_id: str,
    fields: dict[str, str],
    record: dict[str, Any],
    now: datetime,
    meta: dict[str, Any],
) -> list[Observation]:
    """Emit one Observation per non-null field, mapping field -> metric name."""
    out: list[Observation] = []
    for field, metric in fields.items():
        value = record.get(field)
        if value is None:
            continue
        out.append(
            Observation(
                source=source,
                entity_type=entity_type,
                entity_id=entity_id,
                metric=metric,
                value=float(value),
                observed_at=now,
                ingested_at=now,
                meta=meta,
            )
        )
    return out
