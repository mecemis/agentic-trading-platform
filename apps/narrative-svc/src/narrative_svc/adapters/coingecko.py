"""CoinGecko adapter (free tier).

Maps ``/coins/categories`` (CoinGecko's ~700 maintained categories) to narrative
Observations. Categories are the free narrative taxonomy the engine seeds from.
"""

from __future__ import annotations

from datetime import datetime

import httpx

from narrative_svc.adapters.base import build_observations, slugify
from narrative_svc.models import Observation

# CoinGecko response field -> our canonical metric name.
_CATEGORY_FIELDS = {
    "market_cap": "market_cap",
    "volume_24h": "volume_24h",
    "market_cap_change_24h": "market_cap_change_24h",
}


class CoinGeckoAdapter:
    name = "coingecko"
    cost_tier = "free"

    def __init__(self, client: httpx.AsyncClient, *, categories_path: str = "/api/v3/coins/categories") -> None:
        self._client = client
        self._categories_path = categories_path

    async def fetch(self, now: datetime) -> list[Observation]:
        resp = await self._client.get(self._categories_path)
        resp.raise_for_status()
        out: list[Observation] = []
        for cat in resp.json():
            entity_id = cat.get("id") or slugify(cat.get("name", ""))
            if not entity_id:
                continue
            meta = {"name": cat.get("name"), "top_3_coins": cat.get("top_3_coins", [])}
            out.extend(
                build_observations(
                    source=self.name,
                    entity_type="narrative",
                    entity_id=entity_id,
                    fields=_CATEGORY_FIELDS,
                    record=cat,
                    now=now,
                    meta=meta,
                )
            )
        return out
