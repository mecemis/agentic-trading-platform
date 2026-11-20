"""Free-first crypto news ingestion via RSS.

Keyless and low-cost. Each feed entry becomes an ``EventCandidate`` with the
article link as evidence; symbols are best-effort guessed from the headline and
refined later by the LLM. The feed parser is injected so the transform is
testable without network.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import feedparser  # type: ignore[import-untyped]

from llm_research_svc.ingest.normalizer import content_hash, guess_symbols
from llm_research_svc.models import EventCandidate
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

ParseFn = Callable[[str], Any]


def _entry_observed_at(entry: dict[str, Any], fallback: datetime) -> datetime:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            y, mo, d, h, mi, s = parsed[:6]
            return datetime(y, mo, d, h, mi, s, tzinfo=UTC)
        except (TypeError, ValueError):
            return fallback
    return fallback


def entry_to_candidate(
    entry: dict[str, Any],
    *,
    feed_url: str,
    universe: list[str],
    fallback_observed_at: datetime,
) -> EventCandidate | None:
    """Transform one RSS entry into a candidate. None if it lacks title/link."""
    title = (entry.get("title") or "").strip()
    link = (entry.get("link") or "").strip()
    if not title or not link:
        return None
    body = (entry.get("summary") or entry.get("description") or "").strip()
    observed_at = _entry_observed_at(entry, fallback_observed_at)
    symbols = guess_symbols(f"{title} {body}", universe)
    return EventCandidate(
        candidate_id=(entry.get("id") or link),
        title=title,
        body=body,
        source="news_rss",
        observed_at=observed_at,
        evidence_urls=[link],
        source_hashes=[content_hash(title, body, link)],
        event_type_hint=None,  # news: let the LLM classify the type
        symbols=symbols,
        extra={"feed": feed_url},
    )


class NewsRssAdapter:
    """Fetch + normalize configured RSS feeds into candidates."""

    name = "news_rss"

    def __init__(
        self,
        *,
        rss_urls: list[str],
        universe: list[str],
        parser: ParseFn = feedparser.parse,
    ) -> None:
        self._rss_urls = rss_urls
        self._universe = universe
        self._parser = parser

    async def fetch(self) -> list[EventCandidate]:
        """Parse every feed (fail-soft per feed) and return candidates."""
        now = get_clock().now()
        candidates: list[EventCandidate] = []
        for url in self._rss_urls:
            try:
                parsed = await asyncio.to_thread(self._parser, url)
            except Exception as exc:  # noqa: BLE001 — one bad feed must not kill ingestion
                logger.warning("news_rss_parse_failed", feed=url, error=str(exc))
                continue
            entries = parsed.get("entries", []) if hasattr(parsed, "get") else getattr(parsed, "entries", [])
            for entry in entries:
                candidate = entry_to_candidate(
                    dict(entry),
                    feed_url=url,
                    universe=self._universe,
                    fallback_observed_at=now,
                )
                if candidate is not None:
                    candidates.append(candidate)
        return candidates
