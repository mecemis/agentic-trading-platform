"""TokenScorer -- reads the point-in-time store and scores tokens.

Requires market_cap + volume_24h to score (a token without them can't be risk-
tiered); price_change_24h defaults to neutral when absent. Every snapshot carries
the factor breakdown + evidence (the observation ids that produced it).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from narrative_svc.narrative.listings import listing_signal
from narrative_svc.scoring.model import (
    RiskTier,
    TokenFeatures,
    UnlockEvent,
    fdv_mcap_ratio,
    float_ratio,
    liquidity_ratio,
    risk_tier,
    token_score,
    unlock_risk,
)
from narrative_svc.scoring.universe import is_investable
from narrative_svc.store.base import FeatureStore

# Core CoinGecko fields + CoinMarketCap enrichment (multi-horizon momentum, tags).
# CMC enrichment is keyed by slug; absent when CG id and CMC slug diverge.
_OPTIONAL = (
    "price",
    "price_change_24h",
    "fdv",
    "circulating_supply",
    "total_supply",
    "price_change_7d",
    "price_change_30d",
    "vc_backed",
    "cex_listed",
    "dev_commits_4w",
    "dev_stars",
    "dev_contributors",
    "vc_total_raised",
    "vc_round_count",
    "vc_latest_round_ms",
    "insider_allocation_pct",
    "unlock_next_ts",
    "unlock_30d_tokens",
    "smart_money_net_inflow",
    "smart_money_wallets",
)


def _unlock_event(next_ts: Any, w30: Any, circulating: float | None, now: datetime) -> UnlockEvent | None:
    """Build the acute-unlock event from the DeFiLlama timing obs: days until the next
    unlock + the 30-day token total as a fraction of circulating supply."""
    if next_ts is None or w30 is None or not circulating:
        return None
    days_until = max(int((next_ts.value - now.timestamp()) / 86400.0), 0)
    return UnlockEvent(days_until=days_until, pct_of_float=w30.value / circulating)


@dataclass(frozen=True)
class TokenScoreSnapshot:
    token_id: str
    symbol: str | None
    name: str | None
    market_cap: float | None
    price: float | None
    score: float
    risk_tier: RiskTier
    features: dict[str, float | None]
    as_of: datetime
    evidence: list[dict[str, Any]] = field(default_factory=list)
    unlock_risk: float = 0.0  # supply-overhang severity [0,1]; drives portfolio weighting
    vc_backers: list[str] = field(default_factory=list)  # named lead investors (SoSoValue)
    vc_latest_round: str | None = None  # most recent round type, e.g. "Series A"


class TokenScorer:
    def __init__(self, store: FeatureStore) -> None:
        self._store = store

    async def score(self, now: datetime) -> list[TokenScoreSnapshot]:
        snapshots: list[TokenScoreSnapshot] = []
        for token_id in await self._store.entities("token", as_of=now):
            snap = await self._score_one(token_id, now)
            if snap is not None:
                snapshots.append(snap)
        return snapshots

    async def score_one(self, token_id: str, now: datetime) -> TokenScoreSnapshot | None:
        """Score a single token (None if it lacks core metrics or isn't investable)."""
        return await self._score_one(token_id, now)

    async def _score_one(self, token_id: str, now: datetime) -> TokenScoreSnapshot | None:
        mcap = await self._store.latest("token", token_id, "market_cap", as_of=now)
        vol = await self._store.latest("token", token_id, "volume_24h", as_of=now)
        if mcap is None or vol is None:
            return None  # can't risk-tier without size + liquidity

        meta = mcap.meta or {}
        if not is_investable(meta.get("symbol"), meta.get("name")):
            return None  # stablecoins / wrapped / staked proxies aren't opportunities

        opt = {m: await self._store.latest("token", token_id, m, as_of=now) for m in _OPTIONAL}
        features = TokenFeatures(
            market_cap=mcap.value,
            volume_24h=vol.value,
            price_change_24h=opt["price_change_24h"].value if opt["price_change_24h"] else 0.0,
            fdv=opt["fdv"].value if opt["fdv"] else None,
            circulating_supply=opt["circulating_supply"].value if opt["circulating_supply"] else None,
            total_supply=opt["total_supply"].value if opt["total_supply"] else None,
        )
        used = [mcap, vol, opt["price_change_24h"], opt["fdv"]]
        evidence = [
            {"source": o.source, "metric": o.metric, "observed_at": o.observed_at.isoformat()}
            for o in used
            if o is not None
        ]
        # Unlock timing (DeFiLlama emissions CDN) feeds the calibrated acute-risk hook:
        # nearest future unlock (proximity) + its 30-day token total as pct of float.
        unlock_event = _unlock_event(opt["unlock_next_ts"], opt["unlock_30d_tokens"], features.circulating_supply, now)
        ur = unlock_risk(features, unlock_event=unlock_event)
        fr = float_ratio(features)
        listing = await listing_signal(self._store, token_id, now)
        # VC fundraising enrichment (SoSoValue) — round-count obs carries the rich meta.
        vc_obs = opt["vc_round_count"]
        vc_meta = vc_obs.meta if vc_obs else {}
        return TokenScoreSnapshot(
            token_id=token_id,
            symbol=meta.get("symbol"),
            name=meta.get("name"),
            market_cap=mcap.value,
            price=opt["price"].value if opt["price"] else None,
            score=token_score(features, unlock_event=unlock_event),
            risk_tier=risk_tier(features, unlock_event=unlock_event),
            features={
                "fdv_mcap_ratio": fdv_mcap_ratio(features),
                "liquidity_ratio": round(liquidity_ratio(features), 4),
                "float_ratio": round(fr, 4) if fr is not None else None,
                "unlock_risk": round(ur, 4),
                # CoinMarketCap enrichment (None when CMC has no row for this slug).
                "momentum_7d": opt["price_change_7d"].value if opt["price_change_7d"] else None,
                "momentum_30d": opt["price_change_30d"].value if opt["price_change_30d"] else None,
                "vc_backed": opt["vc_backed"].value if opt["vc_backed"] else None,
                "cex_listed": opt["cex_listed"].value if opt["cex_listed"] else None,
                # Listing breadth (market-pair count), its window change, new-listing flag.
                "listing_breadth": listing.breadth or None,
                "listing_change": round(listing.breadth_change, 4),
                "new_listing": 1.0 if listing.is_new_listing else 0.0,
                # Dev-activity quality filter (CoinGecko GitHub stats; top-N tokens only).
                "dev_commits_4w": opt["dev_commits_4w"].value if opt["dev_commits_4w"] else None,
                "dev_stars": opt["dev_stars"].value if opt["dev_stars"] else None,
                "dev_contributors": opt["dev_contributors"].value if opt["dev_contributors"] else None,
                # VC fundraising profile (SoSoValue; top-N tokens only).
                "vc_total_raised": opt["vc_total_raised"].value if opt["vc_total_raised"] else None,
                "vc_round_count": opt["vc_round_count"].value if opt["vc_round_count"] else None,
                "vc_latest_round_ms": opt["vc_latest_round_ms"].value if opt["vc_latest_round_ms"] else None,
                # Insider allocation % (team/investors/contributors) — overhang quality.
                "insider_allocation_pct": (
                    opt["insider_allocation_pct"].value if opt["insider_allocation_pct"] else None
                ),
                # Unlock timing (DeFiLlama emissions): next-unlock unix ts + 30d unlock as pct of float.
                "unlock_next_ts": opt["unlock_next_ts"].value if opt["unlock_next_ts"] else None,
                "unlock_30d_pct": (unlock_event.pct_of_float if unlock_event else None),
                # Smart-money net DEX inflow (Dune dex.trades, entity-excluded) — display-only,
                # NOT capital-bearing: a monitoring filter, not a validated alpha signal.
                "smart_money_net_inflow": (
                    opt["smart_money_net_inflow"].value if opt["smart_money_net_inflow"] else None
                ),
                "smart_money_wallets": opt["smart_money_wallets"].value if opt["smart_money_wallets"] else None,
            },
            as_of=now,
            evidence=evidence,
            unlock_risk=round(ur, 4),
            vc_backers=list(vc_meta.get("lead_investors") or []),
            vc_latest_round=vc_meta.get("latest_round"),
        )
