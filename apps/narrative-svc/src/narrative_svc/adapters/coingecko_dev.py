"""CoinGecko developer-activity adapter (free tier) -- code-quality filter.

``/coins/{id}`` with ``developer_data=true`` returns pre-computed GitHub stats —
commits in the last 4 weeks, stars, contributors — so we get "is this project
being built?" without touching the GitHub API (whose unauthenticated limit is too
low). Keyed by CoinGecko id, so the obs line up with our token records directly.

Dependent + bounded: driven with the top-N token ids so it stays a handful of
calls, and resilient per token (a 429/error on one is logged and skipped). 429s
retried with backoff — the free tier is strict.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import httpx

from narrative_svc.models import Observation

_DEV_FIELDS = {
    "commit_count_4_weeks": "dev_commits_4w",
    "stars": "dev_stars",
    "pull_request_contributors": "dev_contributors",
}


class CoinGeckoDevActivityAdapter:
    name = "coingecko"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        token_ids: Iterable[str],
        *,
        coins_path: str = "/api/v3/coins",
        max_retries: int = 3,
        backoff_base: float = 2.0,
    ) -> None:
        self._client = client
        self._token_ids = list(token_ids)
        self._coins_path = coins_path
        self._max_retries = max_retries
        self._backoff_base = backoff_base

    async def fetch(self, now: datetime) -> list[Observation]:
        # Lazy import: platform_observability <-> platform_config cold-import cycle.
        from platform_observability import get_logger

        log = get_logger(__name__)
        out: list[Observation] = []
        for token_id in self._token_ids:
            try:
                dev = await self._fetch_dev(token_id)
            except Exception as exc:  # noqa: BLE001 - one bad token must not sink the rest
                log.warning("dev_activity_failed", token=token_id, error=str(exc))
                continue
            for field, metric in _DEV_FIELDS.items():
                value = dev.get(field)
                if value is None:
                    continue
                out.append(
                    Observation(
                        source=self.name,
                        entity_type="token",
                        entity_id=token_id,
                        metric=metric,
                        value=float(value),
                        observed_at=now,
                        ingested_at=now,
                        meta={},
                    )
                )
        return out

    async def _fetch_dev(self, token_id: str) -> dict[str, Any]:
        url = (
            f"{self._coins_path}/{token_id}?localization=false&tickers=false"
            f"&market_data=false&community_data=false&developer_data=true&sparkline=false"
        )
        for attempt in range(self._max_retries):
            resp = await self._client.get(url)
            if resp.status_code == 429 and attempt < self._max_retries - 1:
                await asyncio.sleep(self._backoff_base * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json().get("developer_data") or {}
        return {}
