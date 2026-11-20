"""CoinGecko markets adapter (free tier) -- token-level metrics.

Maps ``/coins/markets`` rows to token Observations (price, market cap, FDV,
volume, supply). These feed the token scoring model + risk tiers. The per-coin
mapping is exposed as ``token_observations_from_coin`` so the category-members
adapter (membership) can reuse it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from narrative_svc.adapters.base import build_observations
from narrative_svc.models import Observation

# CoinGecko field -> our canonical metric (direct, null-skipped).
_TOKEN_FIELDS = {
    "current_price": "price",
    "market_cap": "market_cap",
    "fully_diluted_valuation": "fdv",
    "total_volume": "volume_24h",
    "circulating_supply": "circulating_supply",
    "total_supply": "total_supply",
}


def token_observations_from_coin(
    coin: dict[str, Any], now: datetime, *, source: str = "coingecko"
) -> list[Observation]:
    """Map one ``/coins/markets`` row to token Observations (null metrics skipped)."""
    entity_id = coin.get("id")
    if not entity_id:
        return []
    meta = {
        "name": coin.get("name"),
        "symbol": (coin.get("symbol") or "").upper(),
        "market_cap_rank": coin.get("market_cap_rank"),
    }
    out = build_observations(
        source=source,
        entity_type="token",
        entity_id=entity_id,
        fields=_TOKEN_FIELDS,
        record=coin,
        now=now,
        meta=meta,
    )
    # 24h change comes as a percentage; store as a fraction.
    pct = coin.get("price_change_percentage_24h")
    if pct is not None:
        out.append(
            Observation(
                source=source,
                entity_type="token",
                entity_id=entity_id,
                metric="price_change_24h",
                value=float(pct) / 100.0,
                observed_at=now,
                ingested_at=now,
                meta=meta,
            )
        )
    return out


class CoinGeckoMarketsAdapter:
    name = "coingecko"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        markets_path: str = "/api/v3/coins/markets",
        per_page: int = 250,
        pages: int = 1,
    ) -> None:
        self._client = client
        self._markets_path = markets_path
        self._per_page = per_page
        self._pages = pages

    async def fetch(self, now: datetime) -> list[Observation]:
        out: list[Observation] = []
        for page in range(1, self._pages + 1):
            url = (
                f"{self._markets_path}?vs_currency=usd&order=market_cap_desc"
                f"&per_page={self._per_page}&page={page}&sparkline=false"
            )
            resp = await self._client.get(url)
            resp.raise_for_status()
            for coin in resp.json():
                out.extend(token_observations_from_coin(coin, now, source=self.name))
        return out
