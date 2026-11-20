"""SoSoValue allocation adapter -- per-token insider-overhang enrichment (free tier).

How much of a token's supply sits with insiders (team / investors / core contributors
/ strategic backers) vs the community (ecosystem / foundation / treasury / airdrop /
staking / launch). Insider-held supply is the dangerous overhang — it eventually
unlocks and sells. Complements FDV/MC, which says *how much* is locked but not *who
holds it*. The closest free read on unlock risk now that unlock *timing* is paywalled
everywhere (DeFiLlama / CryptoRank vesting both paid; CoinMarketCal signup broken).

Source: SoSoValue `GET /currencies/{currency_id}/token-economics` -> `token_allocation`.
Same drill shape as the fundraising adapter: symbol -> currency_id (shared cached map),
top-N scored tokens, paced + 429 retry for the 20/min free limit, resilient per token.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import httpx

from narrative_svc.models import Observation

# A holder is "insider" if its label matches an insider keyword and NOT an exclude
# keyword (exclude wins, so "Community Advisors" is not counted).
_INSIDER_KW = (
    "team",
    "advisor",
    "investor",
    "contributor",
    "seed",
    "private",
    "strategic",
    "backer",
    "presale",
    "pre-sale",
    "venture",
)
_EXCLUDE_KW = (
    "community",
    "ecosystem",
    "foundation",
    "treasury",
    "airdrop",
    "staking",
    "reward",
    "public",
    "liquidity",
    "launch",
)
_MAX_TOP_HOLDERS = 5


def _is_insider(holder: str) -> bool:
    h = holder.lower()
    if any(x in h for x in _EXCLUDE_KW):
        return False
    return any(k in h for k in _INSIDER_KW)


class SoSoValueAllocationAdapter:
    name = "sosovalue"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        currency_by_symbol: Mapping[str, str],
        tokens: Iterable[tuple[str, str | None]],
        *,
        path_prefix: str = "/openapi/v1/currencies",
        request_interval: float = 0.0,
        max_retries: int = 4,
        retry_backoff: float = 4.0,
    ) -> None:
        self._client = client
        self._cur = {sym.upper(): cid for sym, cid in currency_by_symbol.items()}
        self._tokens = list(tokens)
        self._path_prefix = path_prefix
        self._request_interval = request_interval
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff

    async def fetch(self, now: datetime) -> list[Observation]:
        # Lazy import: platform_observability <-> platform_config cold-import cycle.
        from platform_observability import get_logger

        log = get_logger(__name__)
        out: list[Observation] = []
        called = False
        for token_id, symbol in self._tokens:
            currency_id = self._cur.get((symbol or "").upper())
            if currency_id is None:
                continue
            if called and self._request_interval:
                await asyncio.sleep(self._request_interval)  # stay under the 20/min limit
            called = True
            try:
                allocation = await self._fetch_allocation(currency_id)
            except Exception as exc:  # noqa: BLE001 - one bad token must not sink the rest
                log.warning("allocation_failed", token=token_id, error=str(exc))
                continue
            obs = self._observation(token_id, symbol, allocation, now)
            if obs is not None:
                out.append(obs)
        return out

    def _observation(
        self, token_id: str, symbol: str | None, allocation: list[dict[str, Any]], now: datetime
    ) -> Observation | None:
        holders = [
            (str(a.get("holder")), float(a["percentage"])) for a in allocation if a.get("percentage") is not None
        ]
        if not holders:
            return None
        insider_pct = round(sum(pct for holder, pct in holders if _is_insider(holder)), 4)
        top = [[holder, pct] for holder, pct in sorted(holders, key=lambda hp: hp[1], reverse=True)[:_MAX_TOP_HOLDERS]]
        return Observation(
            source=self.name,
            entity_type="token",
            entity_id=token_id,
            metric="insider_allocation_pct",
            value=insider_pct,
            observed_at=now,
            ingested_at=now,
            meta={"top_holders": top, "symbol": symbol},
        )

    async def _fetch_allocation(self, currency_id: str) -> list[dict[str, Any]]:
        url = f"{self._path_prefix}/{currency_id}/token-economics"
        for attempt in range(self._max_retries):
            resp = await self._client.get(url)
            if resp.status_code == 429 and attempt < self._max_retries - 1:
                await asyncio.sleep(self._retry_backoff * (attempt + 1))  # let the rolling window drain
                continue
            resp.raise_for_status()
            body = resp.json()
            if not isinstance(body, dict) or body.get("code") != 0:
                raise ValueError(f"sosovalue error: {body.get('message') if isinstance(body, dict) else body}")
            data = body.get("data") or {}
            allocation = data.get("token_allocation") if isinstance(data, dict) else None
            return allocation or []
        return []
