"""Opportunities -- dashboard-ready token table grouped by risk tier.

Pure serialization. ``tokens`` is the global ranking by score; ``by_risk_tier``
splits the same tokens into low / medium / high so the dashboard can show the
"separate low / medium / high risk opportunities" view directly.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from narrative_svc.scoring.model import RiskTier
from narrative_svc.scoring.scorer import TokenScoreSnapshot


def token_to_dict(s: TokenScoreSnapshot) -> dict[str, Any]:
    return {
        "id": s.token_id,
        "symbol": s.symbol,
        "name": s.name,
        "market_cap": s.market_cap,
        "price": s.price,
        "score": round(s.score, 4),
        "risk_tier": s.risk_tier.value,
        "features": s.features,
        "vc_backers": s.vc_backers,
        "vc_latest_round": s.vc_latest_round,
        "as_of": s.as_of.isoformat(),
        "evidence": s.evidence,
    }


def build_opportunities(
    snapshots: list[TokenScoreSnapshot], *, generated_at: datetime, top_n: int = 50
) -> dict[str, Any]:
    ranked = sorted(snapshots, key=lambda s: s.score, reverse=True)
    by_tier: dict[str, list[dict[str, Any]]] = {t.value: [] for t in RiskTier}
    for snap in ranked:
        by_tier[snap.risk_tier.value].append(token_to_dict(snap))
    return {
        "generated_at": generated_at.isoformat(),
        # The lists below stop at top_n; these count every scored token.
        "n_scored": len(ranked),
        "tier_counts": {tier: len(items) for tier, items in by_tier.items()},
        "tokens": [token_to_dict(s) for s in ranked[:top_n]],
        "by_risk_tier": {tier: items[:top_n] for tier, items in by_tier.items()},
    }
