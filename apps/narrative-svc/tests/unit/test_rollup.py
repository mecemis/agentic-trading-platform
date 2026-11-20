"""Protocol-TVL -> narrative rollup.

Sums the TVL of a narrative's member tokens that are also DeFiLlama protocols
(joined by gecko_id) into a per-narrative ``tvl`` observation.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.models import Observation
from narrative_svc.narrative.rollup import narrative_tvl_observations
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 3, 1, tzinfo=UTC)


def _proto(pid: str, gecko_id: str | None, tvl: float) -> Observation:
    return Observation(
        source="defillama",
        entity_type="protocol",
        entity_id=pid,
        metric="tvl",
        value=tvl,
        observed_at=_NOW,
        ingested_at=_NOW,
        meta={"gecko_id": gecko_id},
    )


def _members(narrative_id: str, token_ids: list[str]) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="narrative_members",
        entity_id=narrative_id,
        metric="members",
        value=float(len(token_ids)),
        observed_at=_NOW,
        ingested_at=_NOW,
        meta={"token_ids": token_ids},
    )


@pytest.mark.unit
async def test_rollup_sums_member_protocol_tvl() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _proto("aave", "aave", 1000.0),
            _proto("uniswap", "uniswap", 2000.0),
            _proto("orphan", "not-a-member", 9999.0),  # gecko_id in no narrative -> ignored
            _proto("nogecko", None, 5000.0),  # no gecko_id -> can't join -> ignored
            # narrative "defi" -> aave + uniswap (protocols) + somecoin (no protocol)
            _members("defi", ["aave", "uniswap", "somecoin"]),
        ]
    )

    obs = await narrative_tvl_observations(store, _NOW)
    by = {o.entity_id: o for o in obs}

    assert by["defi"].entity_type == "narrative"
    assert by["defi"].metric == "tvl"
    assert by["defi"].value == 3000.0  # 1000 + 2000; somecoin/orphan/nogecko excluded


@pytest.mark.unit
async def test_rollup_zero_when_no_member_protocols() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _proto("aave", "aave", 1000.0),
            _members("memes", ["pepe", "doge"]),  # neither is a protocol
        ]
    )

    obs = await narrative_tvl_observations(store, _NOW)

    assert {o.entity_id: o.value for o in obs} == {"memes": 0.0}
