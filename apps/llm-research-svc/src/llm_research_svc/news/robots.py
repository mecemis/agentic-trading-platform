"""Runtime robots.txt gate for the news feature.

Every outbound page fetch (index + publisher articles) is checked against the
target host's robots.txt at runtime, with a per-host TTL cache. Policy:

* 2xx  → parse and evaluate the rules.
* 404  → no robots.txt: everything is allowed (web convention).
* 401/403/5xx/network error → **fail closed** (disallow) with a short TTL, so
  a transient error does not permanently mute a source, and a host that
  gate-keeps robots.txt is never crawled.

If a source later disallows its news paths, ingestion stops on its own within
one TTL — no deploy needed.
"""

from __future__ import annotations

import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urlsplit

from llm_research_svc.news.http import HttpFetcher
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

_ALLOW_TTL_S = 6 * 3600
_ERROR_TTL_S = 15 * 60


@dataclass(slots=True)
class _CacheEntry:
    parser: urllib.robotparser.RobotFileParser | None  # None -> fail-closed
    allow_all: bool
    expires_at: float


class RobotsGate:
    """Per-host robots.txt cache + allow decision."""

    def __init__(self, *, fetcher: HttpFetcher, user_agent: str) -> None:
        self._fetcher = fetcher
        self._user_agent = user_agent
        self._cache: dict[str, _CacheEntry] = {}

    async def allowed(self, url: str) -> bool:
        """True when ``user_agent`` may fetch ``url`` per the host's robots.txt."""
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return False
        entry = await self._entry_for(parts.scheme, parts.netloc)
        if entry.allow_all:
            return True
        if entry.parser is None:
            return False
        return entry.parser.can_fetch(self._user_agent, url)

    async def _entry_for(self, scheme: str, netloc: str) -> _CacheEntry:
        now = get_clock().now().timestamp()
        cached = self._cache.get(netloc)
        if cached is not None and cached.expires_at > now:
            return cached
        entry = await self._fetch_entry(scheme, netloc, now)
        self._cache[netloc] = entry
        return entry

    async def _fetch_entry(self, scheme: str, netloc: str, now: float) -> _CacheEntry:
        robots_url = f"{scheme}://{netloc}/robots.txt"
        try:
            result = await self._fetcher.get(robots_url)
        except Exception as exc:  # noqa: BLE001 — network error -> fail closed, short TTL
            logger.warning("robots_fetch_failed", host=netloc, error=str(exc))
            return _CacheEntry(parser=None, allow_all=False, expires_at=now + _ERROR_TTL_S)

        if result.status_code == 404:
            return _CacheEntry(parser=None, allow_all=True, expires_at=now + _ALLOW_TTL_S)
        if 200 <= result.status_code < 300:
            parser = urllib.robotparser.RobotFileParser()
            parser.parse(result.text.splitlines())
            return _CacheEntry(parser=parser, allow_all=False, expires_at=now + _ALLOW_TTL_S)

        logger.warning("robots_unavailable_fail_closed", host=netloc, status=result.status_code)
        return _CacheEntry(parser=None, allow_all=False, expires_at=now + _ERROR_TTL_S)
