"""Narrative membership resolver -- score tokens WITHIN a narrative."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from narrative_svc.models import Observation
from narrative_svc.scoring.membership import narrative_member_ids, score_narrative_members
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 3, 1, tzinfo=UTC)


def _tok(tid: str, metric: str, val: float, meta: dict[str, Any] | None = None) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="token",
        entity_id=tid,
        metric=metric,
        value=val,
        observed_at=_NOW,
        ingested_at=_NOW,
        meta=meta or {},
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
async def test_member_ids_empty_when_no_membership() -> None:
    store = InMemoryFeatureStore()
    assert await narrative_member_ids(store, "ghost", _NOW) == []


@pytest.mark.unit
async def test_score_narrative_members_scores_only_members() -> None:
    store = InMemoryFeatureStore()
    uni, rndr = {"symbol": "UNI", "name": "Uniswap"}, {"symbol": "RNDR", "name": "Render"}
    await store.append(
        [
            _tok("uniswap", "market_cap", 2e9, uni),
            _tok("uniswap", "volume_24h", 4e8, uni),
            _tok("render-token", "market_cap", 1e9, rndr),
            _tok("render-token", "volume_24h", 2e8, rndr),
            # a non-member token present in the store — must NOT appear in the result
            _tok("pepe", "market_cap", 1e9, {"symbol": "PEPE", "name": "Pepe"}),
            _tok("pepe", "volume_24h", 2e8, {"symbol": "PEPE", "name": "Pepe"}),
            _members("ai", ["uniswap", "render-token"]),
        ]
    )

    snaps = await score_narrative_members(store, "ai", _NOW)

    assert {s.token_id for s in snaps} == {"uniswap", "render-token"}
    assert all(s.score >= 0.0 for s in snaps)
