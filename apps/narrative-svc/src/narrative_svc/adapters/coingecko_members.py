"""CoinGecko category-members adapter (free tier) -- token↔narrative membership.

For each given category (narrative) id, fetches its tokens via
``/coins/markets?category=...`` and emits:
* token Observations for each member (so members get scored), and
* one ``narrative_members`` Observation per narrative carrying the member token
  ids in ``meta`` (point-in-time membership the resolver reads back).

Driven with the top-K narratives by heat, so it stays a handful of calls.
Resilient per category: a 429/error on one narrative is logged and skipped (it
does NOT sink the others, and is NOT recorded as an empty membership). 429s are
waited out by the shared CoinGeckoPacer (spacing + Retry-After); a CoinGecko API
key still makes the drill faster.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import httpx

from narrative_svc.adapters.coingecko_markets import token_observations_from_coin
from narrative_svc.adapters.coingecko_pacing import CoinGeckoPacer
from narrative_svc.models import Observation


class CoinGeckoCategoryMembersAdapter:
    name = "coingecko"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        category_ids: Iterable[str],
        *,
        markets_path: str = "/api/v3/coins/markets",
        per_page: int = 50,
        pacer: CoinGeckoPacer | None = None,
    ) -> None:
        self._client = client
        self._category_ids = list(category_ids)
        self._markets_path = markets_path
        self._per_page = per_page
        # Pass one pacer to every CoinGecko drill in a cycle so the spacing covers them all.
        self._pacer = pacer or CoinGeckoPacer()

    async def fetch(self, now: datetime) -> list[Observation]:
        # Lazy import: platform_observability <-> platform_config is a cold-import
        # cycle, so importing it here (not at module top) keeps the adapters
        # package safe to import before platform_config is loaded.
        from platform_observability import get_logger

        log = get_logger(__name__)
        out: list[Observation] = []
        for category in self._category_ids:
            try:
                members = await self._fetch_category(category)
            except Exception as exc:  # noqa: BLE001 - one bad category must not sink the rest
                log.warning("members_category_failed", category=category, error=str(exc))
                continue
            token_ids: list[str] = []
            for coin in members:
                out.extend(token_observations_from_coin(coin, now, source=self.name))
                if coin.get("id"):
                    token_ids.append(coin["id"])
            out.append(
                Observation(
                    source=self.name,
                    entity_type="narrative_members",
                    entity_id=category,
                    metric="members",
                    value=float(len(token_ids)),
                    observed_at=now,
                    ingested_at=now,
                    meta={"token_ids": token_ids, "category": category},
                )
            )
        return out

    async def _fetch_category(self, category: str) -> list[dict[str, Any]]:
        url = (
            f"{self._markets_path}?vs_currency=usd&category={category}&order=market_cap_desc"
            f"&per_page={self._per_page}&page=1&sparkline=false"
        )
        resp = await self._pacer.get(self._client, url)
        resp.raise_for_status()
        return list(resp.json())
