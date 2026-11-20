"""CoinGecko /global adapter (free tier, no key).

Crypto-native macro inputs: total market cap, BTC dominance, and total volume as
market-level Observations (entity ``crypto``). Their change over time is the
risk-on/off regime (see narrative/regime.py). Point-in-time: one snapshot per
cycle; history accrues in the store.
"""

from __future__ import annotations

from datetime import datetime

import httpx

from narrative_svc.models import Observation

_ENTITY = "crypto"


class CoinGeckoGlobalAdapter:
    name = "coingecko_global"
    cost_tier = "free"

    def __init__(self, client: httpx.AsyncClient, *, global_path: str = "/api/v3/global") -> None:
        self._client = client
        self._global_path = global_path

    async def fetch(self, now: datetime) -> list[Observation]:
        resp = await self._client.get(self._global_path)
        resp.raise_for_status()
        data = resp.json().get("data") or {}

        readings = {
            "total_market_cap": (data.get("total_market_cap") or {}).get("usd"),
            "btc_dominance": (data.get("market_cap_percentage") or {}).get("btc"),
            "total_volume": (data.get("total_volume") or {}).get("usd"),
        }
        return [
            Observation(
                source=self.name,
                entity_type="market",
                entity_id=_ENTITY,
                metric=metric,
                value=float(value),
                observed_at=now,
                ingested_at=now,
                meta={},
            )
            for metric, value in readings.items()
            if value is not None
        ]
