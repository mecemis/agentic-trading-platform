"""Capital-flows view -- dashboard-ready JSON from rotation metrics + regime.

Pure serialization. The narratives list arrives already sorted strongest-inflow
first, so the dashboard renders a rotation leaderboard directly; ``by_direction``
indexes inflow/outflow for quick filtering, and ``regime`` is the stablecoin
dry-powder gauge that frames the whole board.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from narrative_svc.narrative.etf_flows import EtfFlowSignal
from narrative_svc.narrative.flows import NarrativeFlow


def build_capital_flows(
    flows: list[NarrativeFlow],
    regime: dict[str, Any],
    *,
    etf_flows: list[EtfFlowSignal] | None = None,
    names: Mapping[str, str | None],
    generated_at: datetime,
) -> dict[str, Any]:
    by_direction: dict[str, list[str]] = {}
    for f in flows:
        if f.direction != "neutral":
            by_direction.setdefault(f.direction, []).append(f.narrative_id)

    return {
        "generated_at": generated_at.isoformat(),
        "regime": regime,
        # Institutional bid via US spot ETFs (outside money the crypto-native regime can't see).
        "etf_flows": [
            {
                "id": e.etf_id,
                "latest_net_inflow": e.latest_net_inflow,
                "latest_date": e.latest_date,
                "window_net_inflow": e.window_net_inflow,
                "window_days": e.window_days,
                "net_assets": e.net_assets,
                "direction": e.direction,
            }
            for e in (etf_flows or [])
        ],
        "narratives": [
            {
                "id": f.narrative_id,
                "name": names.get(f.narrative_id) or f.narrative_id,
                "market_cap": f.market_cap,
                "mcap_share": round(f.mcap_share, 6),
                "mcap_share_change": round(f.mcap_share_change, 6),
                "tvl_share_change": round(f.tvl_share_change, 6),
                "volume_share_change": round(f.volume_share_change, 6),
                "mcap_flow_usd": f.mcap_flow_usd,
                "rotation_score": round(f.rotation_score, 4),
                "direction": f.direction,
            }
            for f in flows
        ],
        "by_direction": by_direction,
    }
