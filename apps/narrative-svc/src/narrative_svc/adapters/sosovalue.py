"""SoSoValue ETF adapter -- US spot BTC/ETH ETF daily net flows (free tier).

Aggregate daily net inflow across all US spot Bitcoin / Ether ETFs is the cleanest
read on the *institutional bid* — TradFi money entering or leaving crypto through the
regulated wrapper. It frames the crypto-native macro regime (mcap / dominance /
stablecoins) with an outside-money signal those three can't see.

Source: SoSoValue Data API ``openapi.sosovalue.com/openapi/v1/etfs/summary-history``
(free tier, ``x-soso-api-key`` header set on the shared client). Returns ~1 month of
daily history per call, so we backfill that window as point-in-time Observations (one
per trading day, ``observed_at`` = that day); re-ingest collapses on the natural key.

Live quirk (verified 2026-06-21): recent dates can carry several rows with the same
``date`` but different ``total_net_inflow`` — only the first equals the cumulative-net-
inflow difference (the settled value); the rest are intraday/erroneous. We dedupe by
date, first-wins. Dependent + resilient: one symbol failing is logged and skipped.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import httpx

from narrative_svc.models import Observation

_FIELDS = {
    "total_net_inflow": "etf_net_inflow",  # settled daily net inflow USD (negative = outflow)
    "total_net_assets": "etf_net_assets",  # total ETF net assets USD
    "cum_net_inflow": "etf_cum_net_inflow",  # cumulative net inflow since launch USD
}


class SoSoValueEtfAdapter:
    name = "sosovalue"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        symbols: Iterable[str] = ("BTC", "ETH"),
        *,
        country_code: str = "US",
        path: str = "/openapi/v1/etfs/summary-history",
        limit: int = 60,
    ) -> None:
        self._client = client
        self._symbols = list(symbols)
        self._country = country_code
        self._path = path
        self._limit = limit

    async def fetch(self, now: datetime) -> list[Observation]:
        # Lazy import: platform_observability <-> platform_config cold-import cycle.
        from platform_observability import get_logger

        log = get_logger(__name__)
        out: list[Observation] = []
        for symbol in self._symbols:
            try:
                rows = await self._fetch_symbol(symbol)
            except Exception as exc:  # noqa: BLE001 - one bad symbol must not sink the rest
                log.warning("etf_flows_failed", symbol=symbol, error=str(exc))
                continue
            out.extend(self._observations(symbol, rows, now))
        return out

    def _observations(self, symbol: str, rows: list[dict[str, Any]], now: datetime) -> list[Observation]:
        entity_id = f"{self._country.lower()}-{symbol.lower()}-spot"
        out: list[Observation] = []
        seen: set[str] = set()
        for row in rows:
            raw_date = row.get("date")
            if not raw_date or raw_date in seen:
                continue  # dedupe by date, first-wins (settled value; later dups are noise)
            seen.add(raw_date)
            observed_at = datetime.strptime(raw_date, "%Y-%m-%d").replace(tzinfo=UTC)
            for field, metric in _FIELDS.items():
                value = row.get(field)
                if value is None:
                    continue
                out.append(
                    Observation(
                        source=self.name,
                        entity_type="etf",
                        entity_id=entity_id,
                        metric=metric,
                        value=float(value),
                        observed_at=observed_at,
                        ingested_at=now,
                        meta={"symbol": symbol, "country": self._country},
                    )
                )
        return out

    async def _fetch_symbol(self, symbol: str) -> list[dict[str, Any]]:
        resp = await self._client.get(
            self._path,
            params={"symbol": symbol, "country_code": self._country, "limit": self._limit},
        )
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict) or body.get("code") != 0:
            msg = body.get("message") if isinstance(body, dict) else body
            raise ValueError(f"sosovalue error: {msg}")
        return body.get("data") or []
