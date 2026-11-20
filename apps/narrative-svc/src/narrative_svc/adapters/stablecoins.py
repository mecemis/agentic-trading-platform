"""Stablecoin supply adapter (free tier).

Aggregate stablecoin circulating USD is the cleanest free proxy for *dry powder*
entering or leaving crypto — the market-level risk-on/off regime that frames every
narrative's capital flow. Source: DeFiLlama ``stablecoins.llama.fi`` (free; its TVL
and stablecoin endpoints remain free even though ``/emissions`` and ``/raises`` were
moved behind the paid plan).

The endpoint returns the *full* daily history, so we backfill a trailing window as
point-in-time Observations (one per day, ``observed_at`` = that day). This makes the
regime momentum computable on day one instead of waiting for the store to accumulate.
Re-ingesting is idempotent: each day's natural key collapses to one row.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from narrative_svc.models import Observation

_METRIC = "total_circulating_usd"
_ENTITY_ID = "stablecoins"
_DEFAULT_HISTORY_DAYS = 90


class StablecoinSupplyAdapter:
    name = "stablecoins_llama"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        chart_path: str = "/stablecoincharts/all",
        history_days: int = _DEFAULT_HISTORY_DAYS,
    ) -> None:
        self._client = client
        self._chart_path = chart_path
        self._history_days = history_days

    async def fetch(self, now: datetime) -> list[Observation]:
        resp = await self._client.get(self._chart_path)
        resp.raise_for_status()
        points = resp.json()
        # Series is oldest -> newest; keep only the trailing window.
        out: list[Observation] = []
        for point in points[-self._history_days :]:
            value = (point.get("totalCirculatingUSD") or {}).get("peggedUSD")
            raw_date = point.get("date")
            if value is None or raw_date is None:
                continue
            observed_at = datetime.fromtimestamp(int(raw_date), tz=UTC)
            out.append(
                Observation(
                    source=self.name,
                    entity_type="market",
                    entity_id=_ENTITY_ID,
                    metric=_METRIC,
                    value=float(value),
                    observed_at=observed_at,
                    ingested_at=now,
                    meta={},
                )
            )
        return out
