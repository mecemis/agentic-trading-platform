"""Narrative membership -- resolve a narrative's member tokens and score them.

Membership is stored as a ``narrative_members`` Observation per narrative whose
``meta.token_ids`` lists the members (point-in-time). ``score_narrative_members``
reads that, then scores exactly those tokens via the existing TokenScorer.
"""

from __future__ import annotations

from datetime import datetime

from narrative_svc.scoring.scorer import TokenScorer, TokenScoreSnapshot
from narrative_svc.store.base import FeatureStore


async def narrative_member_ids(store: FeatureStore, narrative_id: str, as_of: datetime) -> list[str]:
    obs = await store.latest("narrative_members", narrative_id, "members", as_of=as_of)
    if obs is None:
        return []
    return [str(token_id) for token_id in obs.meta.get("token_ids", [])]


async def score_narrative_members(store: FeatureStore, narrative_id: str, now: datetime) -> list[TokenScoreSnapshot]:
    scorer = TokenScorer(store)
    snapshots: list[TokenScoreSnapshot] = []
    for token_id in await narrative_member_ids(store, narrative_id, now):
        snap = await scorer.score_one(token_id, now)
        if snap is not None:
            snapshots.append(snap)
    return snapshots
