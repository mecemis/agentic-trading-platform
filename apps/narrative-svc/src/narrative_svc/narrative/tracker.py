"""NarrativeTracker -- reads the point-in-time store and produces snapshots.

Strength is cross-sectional (a narrative's market-cap percentile vs its peers).
Momentum/acceleration come from accumulated history; on the very first ingest
(no series yet) momentum falls back to CoinGecko's 24h change field so the
dashboard is useful from day one and sharpens as point-in-time history compounds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from narrative_svc.narrative.metrics import (
    LifecycleFeatures,
    LifecycleStage,
    acceleration,
    classify_lifecycle,
    drawdown_from_peak,
    momentum,
    percentile_rank,
)
from narrative_svc.store.base import FeatureStore


@dataclass(frozen=True)
class NarrativeSnapshot:
    narrative_id: str
    name: str | None
    market_cap: float | None
    volume_24h: float | None
    strength: float
    momentum: float
    acceleration: float
    drawdown_from_peak: float
    lifecycle: LifecycleStage
    as_of: datetime
    evidence: list[dict[str, Any]] = field(default_factory=list)
    tvl: float | None = None  # rolled-up TVL of member-token protocols (Slice 2c)


class NarrativeTracker:
    def __init__(self, store: FeatureStore, *, momentum_window: int = 1) -> None:
        self._store = store
        self._window = momentum_window

    async def snapshot(self, now: datetime) -> list[NarrativeSnapshot]:
        ids = await self._store.entities("narrative", as_of=now)

        # Cross-sectional population for strength percentiles.
        latest_mcap: dict[str, float] = {}
        for nid in ids:
            obs = await self._store.latest("narrative", nid, "market_cap", as_of=now)
            if obs is not None:
                latest_mcap[nid] = obs.value
        population = list(latest_mcap.values())

        snapshots: list[NarrativeSnapshot] = []
        for nid in ids:
            snapshots.append(await self._build(nid, now, population))
        return snapshots

    async def _build(self, nid: str, now: datetime, population: list[float]) -> NarrativeSnapshot:
        mcap = await self._store.latest("narrative", nid, "market_cap", as_of=now)
        vol = await self._store.latest("narrative", nid, "volume_24h", as_of=now)
        chg = await self._store.latest("narrative", nid, "market_cap_change_24h", as_of=now)
        tvl_obs = await self._store.latest("narrative", nid, "tvl", as_of=now)
        history = [o.value for o in await self._store.history("narrative", nid, "market_cap", until=now)]

        strength = percentile_rank(mcap.value, population) if mcap and population else 0.0
        mom = momentum(history, self._window)
        if mom is None:
            mom = chg.value / 100.0 if chg is not None else 0.0
        acc = acceleration(history, self._window) or 0.0
        ddown = drawdown_from_peak(history, lookback=len(history)) if history else 0.0
        stage = classify_lifecycle(LifecycleFeatures(strength, mom, acc, ddown))

        evidence = [
            {"source": o.source, "metric": o.metric, "observed_at": o.observed_at.isoformat()}
            for o in (mcap, vol, chg)
            if o is not None
        ]
        return NarrativeSnapshot(
            narrative_id=nid,
            name=mcap.meta.get("name") if mcap else None,
            market_cap=mcap.value if mcap else None,
            volume_24h=vol.value if vol else None,
            strength=strength,
            momentum=mom,
            acceleration=acc,
            drawdown_from_peak=ddown,
            lifecycle=stage,
            as_of=now,
            evidence=evidence,
            tvl=tvl_obs.value if tvl_obs else None,
        )
