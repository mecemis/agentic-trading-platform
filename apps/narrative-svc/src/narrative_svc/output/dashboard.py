"""Narrative radar -- dashboard-ready JSON from narrative snapshots.

Pure serialization. The React dashboard (or any client) consumes this directly:
narratives ranked by strength, plus a lifecycle-stage index for the radar view.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from narrative_svc.narrative.tracker import NarrativeSnapshot


def build_narrative_radar(snapshots: list[NarrativeSnapshot], *, generated_at: datetime) -> dict[str, Any]:
    ranked = sorted(snapshots, key=lambda s: s.strength, reverse=True)

    by_stage: dict[str, list[str]] = {}
    for snap in ranked:
        by_stage.setdefault(snap.lifecycle.value, []).append(snap.narrative_id)

    return {
        "generated_at": generated_at.isoformat(),
        "narratives": [
            {
                "id": s.narrative_id,
                "name": s.name,
                "market_cap": s.market_cap,
                "volume_24h": s.volume_24h,
                "tvl": s.tvl,
                "strength": round(s.strength, 4),
                "momentum": round(s.momentum, 4),
                "acceleration": round(s.acceleration, 4),
                "drawdown_from_peak": round(s.drawdown_from_peak, 4),
                "lifecycle": s.lifecycle.value,
                "as_of": s.as_of.isoformat(),
                "evidence": s.evidence,
            }
            for s in ranked
        ],
        "by_stage": by_stage,
    }
