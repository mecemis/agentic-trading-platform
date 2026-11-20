"""Materialize the dashboard views from the point-in-time store.

Single source of truth for the rendered radar / opportunities / portfolios /
per-narrative-token payloads. The ingest cycle calls this to persist snapshots;
the read API serves those snapshots (and falls back to the same builders when no
snapshot exists yet), so materialized and recomputed output are byte-identical.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from narrative_svc.narrative.etf_flows import US_SPOT_ETF_IDS, etf_flow_signal
from narrative_svc.narrative.flows import narrative_flows
from narrative_svc.narrative.regime import macro_regime
from narrative_svc.narrative.tracker import NarrativeTracker
from narrative_svc.output import (
    build_capital_flows,
    build_narrative_radar,
    build_opportunities,
    build_portfolios_view,
)
from narrative_svc.portfolio import build_portfolios
from narrative_svc.scoring.membership import score_narrative_members
from narrative_svc.scoring.scorer import TokenScorer
from narrative_svc.store.base import FeatureStore
from narrative_svc.store.snapshots import SnapshotStore

# View keys persisted to the snapshot store, one rendered payload each.
SNAPSHOT_VIEW_KEYS = ("radar", "opportunities", "portfolios", "narrative_tokens", "capital_flows")


async def build_dashboard_views(store: FeatureStore, now: datetime) -> dict[str, Any]:
    """Render every dashboard view from the store as of ``now``.

    ``narrative_tokens`` is a map ``{narrative_id: opportunities_view}`` for every
    narrative that has recorded membership (the ones the cycle drilled into).
    """
    narratives = await NarrativeTracker(store).snapshot(now)
    radar = build_narrative_radar(narratives, generated_at=now)

    tokens = await TokenScorer(store).score(now)
    opportunities = build_opportunities(tokens, generated_at=now)
    portfolios = build_portfolios_view(build_portfolios(tokens, now), generated_at=now)

    narrative_tokens: dict[str, Any] = {}
    for nid in await store.entities("narrative_members", as_of=now):
        members = await score_narrative_members(store, nid, now)
        narrative_tokens[nid] = build_opportunities(members, generated_at=now)

    flows = await narrative_flows(store, now)
    regime = await macro_regime(store, now)
    etf_flows = [await etf_flow_signal(store, now, etf_id=eid) for eid in US_SPOT_ETF_IDS]
    names = {s.narrative_id: s.name for s in narratives}
    capital_flows = build_capital_flows(flows, regime, etf_flows=etf_flows, names=names, generated_at=now)

    return {
        "radar": radar,
        "opportunities": opportunities,
        "portfolios": portfolios,
        "narrative_tokens": narrative_tokens,
        "capital_flows": capital_flows,
    }


async def persist_dashboard_views(snapshot_store: SnapshotStore, views: dict[str, Any], generated_at: datetime) -> None:
    """Persist each materialized view to the snapshot store under its view key."""
    for view_key in SNAPSHOT_VIEW_KEYS:
        await snapshot_store.put(view_key, generated_at, views[view_key])
