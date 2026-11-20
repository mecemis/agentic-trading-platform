"""DeFiLlama unlocks adapter -- forward-dated token unlock timing (free CDN).

The one free source of unlock *timing* (paid everywhere else: DeFiLlama's own
``/api/emissions`` is 402, CryptoRank vesting is tariff-gated, CoinMarketCal signup is
broken). ``defillama-datasets.llama.fi/emissions/{slug}`` is the dataset DeFiLlama's
public unlocks page loads client-side — same data, no key, no HTML scraping.

Per protocol it carries ``documentedData.data`` = per-category cumulative vesting curves
({timestamp, unlocked}). We reduce that to two numbers the scorer feeds into the
already-calibrated ``UnlockEvent`` acute-risk hook: the next future unlock step
(proximity) and the total tokens unlocking over the next 30 days (magnitude; the scorer
divides by circulating supply for pct-of-float). Bounded to the top-N scored tokens,
resilient per token.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

import httpx

from narrative_svc.models import Observation

_MAX_TOP_CATEGORIES = 4


def _next_unlock(
    documented: dict[str, Any], now: datetime, *, window_days: int = 30
) -> tuple[int | None, float, list[tuple[str, float]]]:
    """(next future step timestamp, total tokens unlocking in the window, top categories).

    A category's ``unlocked`` series is cumulative; a positive step between consecutive
    points is an unlock. The next step is the soonest future one across all categories;
    the window total sums positive steps whose timestamp falls in (now, now + window]."""
    now_ts = int(now.timestamp())
    window_end = int((now + timedelta(days=window_days)).timestamp())
    next_ts: int | None = None
    by_category: dict[str, float] = {}
    for series in documented.get("data") or []:
        points = sorted(series.get("data") or [], key=lambda p: p["timestamp"])
        label = str(series.get("label"))
        for prev, cur in zip(points, points[1:], strict=False):
            ts = int(cur["timestamp"])
            delta = float(cur["unlocked"]) - float(prev["unlocked"])
            if ts <= now_ts or delta <= 0:
                continue
            if next_ts is None or ts < next_ts:
                next_ts = ts
            if ts <= window_end:
                by_category[label] = by_category.get(label, 0.0) + delta
    window_tokens = round(sum(by_category.values()), 4)
    top = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)[:_MAX_TOP_CATEGORIES]
    return next_ts, window_tokens, top


class DeFiLlamaUnlocksAdapter:
    name = "defillama_unlocks"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        slug_by_token: Mapping[str, str],
        tokens: Iterable[tuple[str, str | None]],
        *,
        path_prefix: str = "/emissions",
        window_days: int = 30,
    ) -> None:
        self._client = client
        self._slug = dict(slug_by_token)
        self._tokens = list(tokens)
        self._path_prefix = path_prefix
        self._window_days = window_days

    async def fetch(self, now: datetime) -> list[Observation]:
        # Lazy import: platform_observability <-> platform_config cold-import cycle.
        from platform_observability import get_logger

        log = get_logger(__name__)
        out: list[Observation] = []
        for token_id, _symbol in self._tokens:
            slug = self._slug.get(token_id)
            if slug is None:
                continue  # no DeFiLlama emissions schedule for this token
            try:
                documented = await self._fetch_documented(slug)
            except Exception as exc:  # noqa: BLE001 - one bad token must not sink the rest
                log.warning("unlocks_failed", token=token_id, slug=slug, error=str(exc))
                continue
            out.extend(self._observations(token_id, documented, now))
        return out

    def _observations(self, token_id: str, documented: dict[str, Any], now: datetime) -> list[Observation]:
        next_ts, window_tokens, top = _next_unlock(documented, now, window_days=self._window_days)
        if next_ts is None:
            return []  # fully unlocked -> no acute event
        meta = {"top_categories": [[label, amount] for label, amount in top], "window_days": self._window_days}
        return [
            self._obs(token_id, "unlock_next_ts", float(next_ts), now, meta),
            self._obs(token_id, "unlock_30d_tokens", window_tokens, now, meta),
        ]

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

    async def _fetch_documented(self, slug: str) -> dict[str, Any]:
        resp = await self._client.get(f"{self._path_prefix}/{slug}")
        resp.raise_for_status()
        body = resp.json()
        documented = body.get("documentedData") if isinstance(body, dict) else None
        return documented or {}
