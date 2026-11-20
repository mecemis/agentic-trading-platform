"""SoSoValue fundraising adapter -- per-token VC-backing enrichment (free tier).

Upgrades the `vc_backed` tag (a CMC fund-label) into a real funding profile: total
raised, round count, latest-round recency, and the named lead investors (a16z /
Paradigm / Dragonfly …). The conviction read on a token — who backed it, how much,
how recently.

Source: SoSoValue Data API. A token's CoinGecko symbol is mapped to a SoSoValue
``currency_id`` (from ``GET /currencies``, fetched once per cycle), then
``GET /currencies/{currency_id}/fundraising`` returns its rounds. Dependent + bounded
(driven with the top-N scored tokens) + resilient (one token failing is logged and
skipped). Keyed by our token id so the obs enrich the token record directly.

Field reality (verified 2026-06-22; the docs were wrong): round date is ``timestamp``
(ms string, not ``date``); amount is bare millions in ``amount`` with a display string
in ``amount_display`` ("$188M"); ``valuation`` is locale-noisy ("néant", "300 M$") and
ignored. Amounts are parsed from ``amount_display`` ($K/$M/$B) first, else ``amount``×1e6.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import httpx

from narrative_svc.models import Observation

_MULT = {"K": 1e3, "M": 1e6, "B": 1e9}
_DISPLAY_RE = re.compile(r"\$?\s*([0-9][0-9,.]*)\s*([KMB])", re.IGNORECASE)
_MAX_LEAD_INVESTORS = 4


def _parse_amount_usd(round_: dict[str, Any]) -> float | None:
    """USD from ``amount_display`` ($K/$M/$B) when present, else bare ``amount`` (millions)."""
    match = _DISPLAY_RE.match(str(round_.get("amount_display") or ""))
    if match:
        return float(match.group(1).replace(",", "")) * _MULT[match.group(2).upper()]
    try:
        return float(str(round_["amount"]).replace(",", "")) * 1e6
    except (KeyError, TypeError, ValueError):
        return None


class SoSoValueFundraisingAdapter:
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
        # Seconds to wait between per-token calls — SoSoValue's free tier is 20/min, so
        # a bare burst of ~30 tokens 429s past the 20th. Production paces; tests pass 0.
        self._request_interval = request_interval
        # 429 retry/backoff: the drill iterates highest-score-first, so without this the
        # top tokens (called while the rolling window is still draining) systematically miss.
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
                continue  # token not in SoSoValue's currency universe
            if called and self._request_interval:
                await asyncio.sleep(self._request_interval)  # stay under the 20/min limit
            called = True
            try:
                rounds = await self._fetch_rounds(currency_id)
            except Exception as exc:  # noqa: BLE001 - one bad token must not sink the rest
                log.warning("fundraising_failed", token=token_id, error=str(exc))
                continue
            out.extend(self._observations(token_id, symbol, rounds, now))
        return out

    def _observations(
        self, token_id: str, symbol: str | None, rounds: list[dict[str, Any]], now: datetime
    ) -> list[Observation]:
        if not rounds:
            return []
        total_usd = 0.0
        has_amount = False
        latest_ms = 0
        latest_round: str | None = None
        leads: list[str] = []
        others: list[str] = []
        for r in rounds:
            amount = _parse_amount_usd(r)
            if amount is not None:
                total_usd += amount
                has_amount = True
            ms = int(r["timestamp"]) if str(r.get("timestamp") or "").isdigit() else 0
            if ms > latest_ms:
                latest_ms, latest_round = ms, (r.get("round") or None)
            for inv in r.get("investors") or []:
                name = inv.get("name")
                if not name:
                    continue
                bucket = leads if inv.get("is_lead_investor") else others
                if name not in bucket:
                    bucket.append(name)
        # Lead investors when any round flags them; else fall back to other named backers.
        investors = (leads or others)[:_MAX_LEAD_INVESTORS]
        meta = {"lead_investors": investors, "latest_round": latest_round, "symbol": symbol}

        out = [self._obs(token_id, "vc_round_count", float(len(rounds)), now, meta)]
        if has_amount:
            out.append(self._obs(token_id, "vc_total_raised", total_usd, now, meta))
        if latest_ms:
            out.append(self._obs(token_id, "vc_latest_round_ms", float(latest_ms), now, meta))
        return out

    def _obs(self, token_id: str, metric: str, value: float, now: datetime, meta: dict[str, Any]) -> Observation:
        return Observation(
            source=self.name,
            entity_type="token",
            entity_id=token_id,
            metric=metric,
            value=value,
            observed_at=now,
            ingested_at=now,
            meta=meta,
        )

    async def _fetch_rounds(self, currency_id: str) -> list[dict[str, Any]]:
        url = f"{self._path_prefix}/{currency_id}/fundraising"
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
            rounds = data.get("fundraising_rounds") if isinstance(data, dict) else None
            return rounds or []
        return []
