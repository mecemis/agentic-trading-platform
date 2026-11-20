"""CryptoPanic news adapter — key-gated (free-first).

Disabled unless an API key is configured, mirroring narrative-svc's paid-source
policy. When enabled it fetches recent posts and normalizes them like the RSS
adapter. HTTP client is injected for testability.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from llm_research_svc.ingest.normalizer import content_hash, guess_symbols
from llm_research_svc.models import EventCandidate
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

_API_URL = "https://cryptopanic.com/api/v1/posts/"


class CryptoPanicAdapter:
    """Key-gated CryptoPanic ingestion. No key -> disabled (returns [])."""

    name = "cryptopanic"

    def __init__(
        self,
        *,
        api_key: str,
        universe: list[str],
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._universe = universe
        self._client = client

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def fetch(self) -> list[EventCandidate]:
        if not self.enabled:
            return []
        now = get_clock().now()
        try:
            client = self._client or httpx.AsyncClient(timeout=10.0)
            close = self._client is None
            try:
                resp = await client.get(
                    _API_URL,
                    params={"auth_token": self._api_key, "kind": "news", "public": "true"},
                )
                resp.raise_for_status()
                data = resp.json()
            finally:
                if close:
                    await client.aclose()
        except Exception as exc:  # noqa: BLE001 — fail-soft
            logger.warning("cryptopanic_fetch_failed", error=str(exc), error_type=type(exc).__name__)
            return []

        return [c for post in data.get("results", []) if (c := self._to_candidate(post, now)) is not None]

    def _to_candidate(self, post: dict[str, Any], now: datetime) -> EventCandidate | None:
        title = (post.get("title") or "").strip()
        url = (post.get("url") or "").strip()
        if not title or not url:
            return None
        observed_at = _parse_ts(post.get("published_at"), now)
        return EventCandidate(
            candidate_id=str(post.get("id") or url),
            title=title,
            body=title,
            source="cryptopanic",
            observed_at=observed_at,
            evidence_urls=[url],
            source_hashes=[content_hash(title, url)],
            event_type_hint=None,
            symbols=guess_symbols(title, self._universe),
            extra={"cryptopanic_id": post.get("id")},
        )


def _parse_ts(value: Any, fallback: datetime) -> datetime:
    if not value:
        return fallback
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)
    except (TypeError, ValueError):
        return fallback
