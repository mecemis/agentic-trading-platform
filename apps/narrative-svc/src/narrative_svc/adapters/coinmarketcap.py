"""CoinMarketCap adapter (Basic plan -- key-gated, free of charge).

Enrichment only: the free CoinGecko tier gives 24h change and basic supply; CMC
adds **multi-horizon momentum** (1h/7d/30d/60d/90d) and curated **tags** (VC-fund
association, exchange listings). Emitted as token Observations keyed by CMC
``slug`` so they line up with the CoinGecko id for the major tokens; where they
don't, the enrichment is simply absent (fail-soft). CMC does NOT expose unlock
schedules on any tier (verified), so this is not the unlock-timing source.
"""

from __future__ import annotations

from datetime import datetime

import httpx

from narrative_svc.models import Observation

# CMC quote field (percent) -> our canonical momentum metric (fraction).
_MOMENTUM = {
    "percent_change_1h": "price_change_1h",
    "percent_change_7d": "price_change_7d",
    "percent_change_30d": "price_change_30d",
    "percent_change_60d": "price_change_60d",
    "percent_change_90d": "price_change_90d",
}


def tag_signals(tags: list[str]) -> dict[str, list[str]]:
    """Split CMC tags into the two we use: VC-fund portfolios and exchange listings.

    CMC tags follow stable suffix conventions: ``<fund>-portfolio`` (e.g.
    ``a16z-portfolio``) and ``<exchange>-listing`` (e.g. ``binance-listing``)."""
    return {
        "vc_funds": [t for t in tags if t.endswith("-portfolio")],
        "cex_listings": [t for t in tags if t.endswith("-listing")],
    }


class CoinMarketCapMarketsAdapter:
    name = "coinmarketcap"
    cost_tier = "free"  # Basic plan is $0 (but key-gated, unlike the public sources)

    def __init__(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        *,
        listings_path: str = "/v1/cryptocurrency/listings/latest",
        limit: int = 200,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._listings_path = listings_path
        self._limit = limit

    async def fetch(self, now: datetime) -> list[Observation]:
        url = f"{self._listings_path}?start=1&limit={self._limit}&convert=USD"
        resp = await self._client.get(url, headers={"X-CMC_PRO_API_KEY": self._api_key, "Accept": "application/json"})
        resp.raise_for_status()

        out: list[Observation] = []
        for coin in resp.json().get("data", []):
            slug = coin.get("slug")
            if not slug:
                continue
            meta = {"name": coin.get("name"), "symbol": (coin.get("symbol") or "").upper()}
            # Listing breadth (count of market pairs across venues) — its change over
            # time is the access/attention signal; diffed by narrative/listings.py.
            npairs = coin.get("num_market_pairs")
            if npairs is not None:
                out.append(self._obs(slug, "num_market_pairs", float(npairs), now, meta))
            quote = (coin.get("quote") or {}).get("USD") or {}
            for field, metric in _MOMENTUM.items():
                value = quote.get(field)
                if value is None:
                    continue
                out.append(self._obs(slug, metric, float(value) / 100.0, now, meta))

            sig = tag_signals(coin.get("tags") or [])
            if sig["vc_funds"]:
                out.append(
                    self._obs(slug, "vc_backed", float(len(sig["vc_funds"])), now, {**meta, "funds": sig["vc_funds"]})
                )
            if sig["cex_listings"]:
                out.append(self._obs(slug, "cex_listed", 1.0, now, {**meta, "exchanges": sig["cex_listings"]}))
        return out

    def _obs(self, slug: str, metric: str, value: float, now: datetime, meta: dict[str, object]) -> Observation:
        return Observation(
            source=self.name,
            entity_type="token",
            entity_id=slug,
            metric=metric,
            value=value,
            observed_at=now,
            ingested_at=now,
            meta=meta,
        )
