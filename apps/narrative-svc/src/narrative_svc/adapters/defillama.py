"""DeFiLlama adapter (free tier).

Maps ``/protocols`` to protocol-level TVL Observations. The tracker later rolls
protocol TVL up to narrative-level liquidity/fundamentals.
"""

from __future__ import annotations

from datetime import datetime

import httpx

from narrative_svc.adapters.base import build_observations, slugify
from narrative_svc.models import Observation

_PROTOCOL_FIELDS = {
    "tvl": "tvl",
    "change_1d": "tvl_change_1d",
}


class DeFiLlamaAdapter:
    name = "defillama"
    cost_tier = "free"

    def __init__(self, client: httpx.AsyncClient, *, protocols_path: str = "/protocols") -> None:
        self._client = client
        self._protocols_path = protocols_path

    async def fetch(self, now: datetime) -> list[Observation]:
        resp = await self._client.get(self._protocols_path)
        resp.raise_for_status()
        out: list[Observation] = []
        for proto in resp.json():
            entity_id = proto.get("slug") or slugify(proto.get("name", ""))
            if not entity_id:
                continue
            meta = {
                "name": proto.get("name"),
                "category": proto.get("category"),
                "chains": proto.get("chains", []),
                # CoinGecko id (when DeFiLlama has it) -> joins protocols to token
                # membership for the narrative-TVL rollup.
                "gecko_id": proto.get("gecko_id"),
            }
            out.extend(
                build_observations(
                    source=self.name,
                    entity_type="protocol",
                    entity_id=entity_id,
                    fields=_PROTOCOL_FIELDS,
                    record=proto,
                    now=now,
                    meta=meta,
                )
            )
        return out
