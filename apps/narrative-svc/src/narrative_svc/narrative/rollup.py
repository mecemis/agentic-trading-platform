"""Protocol-TVL -> narrative rollup.

Composes data already in the store (DeFiLlama protocols + token↔narrative
membership) — no new external calls. A narrative's TVL is the sum of its member
tokens' protocol TVL, joined by ``gecko_id``. Emitted as a per-narrative ``tvl``
Observation so the tracker/radar surface it like any other narrative metric.
"""

from __future__ import annotations

from datetime import datetime

from narrative_svc.models import Observation
from narrative_svc.scoring.membership import narrative_member_ids
from narrative_svc.store.base import FeatureStore

_ROLLUP_SOURCE = "rollup"


async def _tvl_by_gecko_id(store: FeatureStore, as_of: datetime) -> dict[str, float]:
    """Latest protocol TVL keyed by the protocol's CoinGecko id (where present)."""
    mapping: dict[str, float] = {}
    for protocol_id in await store.entities("protocol", as_of=as_of):
        obs = await store.latest("protocol", protocol_id, "tvl", as_of=as_of)
        if obs is None:
            continue
        gecko_id = obs.meta.get("gecko_id")
        if gecko_id:
            mapping[gecko_id] = obs.value
    return mapping


async def narrative_tvl_observations(store: FeatureStore, now: datetime) -> list[Observation]:
    tvl_by_gecko = await _tvl_by_gecko_id(store, now)
    out: list[Observation] = []
    for narrative_id in await store.entities("narrative_members", as_of=now):
        member_ids = await narrative_member_ids(store, narrative_id, now)
        total = sum(tvl_by_gecko.get(token_id, 0.0) for token_id in member_ids)
        out.append(
            Observation(
                source=_ROLLUP_SOURCE,
                entity_type="narrative",
                entity_id=narrative_id,
                metric="tvl",
                value=total,
                observed_at=now,
                ingested_at=now,
                meta={},
            )
        )
    return out
