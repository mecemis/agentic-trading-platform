"""Which US tickers news may be tagged to.

Read from ``market_data.instruments`` rather than configured here. That table is
kept in step with what the platform actually ingests (market-data derives its
live equity universe from the watchlist and the scanner, then re-seeds the
registry), so news coverage follows coverage instead of drifting behind a second
hardcoded list that someone has to remember to edit.

The set is held live: :class:`~llm_research_svc.news.mapping.AssetMapper` keeps a
reference to the same object, so a refresh here widens tagging on the next
article without rebuilding the mapper.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

_SQL = """
SELECT symbol
FROM market_data.instruments
WHERE asset_class = 'us_equity' AND is_active
ORDER BY symbol
"""


class EquityNewsUniverse:
    """Live set of equity tickers, refreshed from the instrument registry.

    Falls back to the configured list and never empties itself: an empty answer
    from a failed query would silently turn every equity article into untagged
    noise, which is indistinguishable from "there is no equity news".
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None,
        fallback: list[str],
        ttl_s: float = 900.0,
    ) -> None:
        self._session_factory = session_factory
        self._fallback = [s.strip().upper() for s in fallback if s.strip()]
        self._ttl_s = ttl_s
        #: Mutated in place — the mapper holds this exact object.
        self.symbols: set[str] = set(self._fallback)
        self._refreshed_at: float | None = None

    async def refresh(self, *, force: bool = False) -> set[str]:
        """Re-read the registry when the cache is stale. Never raises."""
        now = get_clock().now().timestamp()
        if not force and self._refreshed_at is not None and now - self._refreshed_at < self._ttl_s:
            return self.symbols
        if self._session_factory is None:
            return self.symbols

        try:
            async with self._session_factory() as session:
                rows = await session.execute(text(_SQL))
                found = {str(r[0]).strip().upper() for r in rows.fetchall() if str(r[0]).strip()}
        except Exception:
            logger.exception("equity_news_universe_refresh_failed")
            return self.symbols

        self._refreshed_at = now
        if not found:
            # Registry not seeded yet (cold start). Keep the fallback rather
            # than tagging nothing.
            logger.info("equity_news_universe_empty_registry", kept=len(self.symbols))
            return self.symbols

        target = found | set(self._fallback)
        added = target - self.symbols
        # In-place so the mapper sees it without being rebuilt.
        self.symbols.clear()
        self.symbols.update(target)
        logger.info("equity_news_universe_refreshed", total=len(target), added=len(added))
        return self.symbols
