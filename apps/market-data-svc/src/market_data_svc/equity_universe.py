"""Which US equities the live 1h/1d ingester follows.

The list used to be 29 tickers typed into ``config.py``. That is the wrong shape
for a platform whose scanners surface names on their own: the Squeeze Radar and
the sector board keep naming mid-caps, the operator watches them, and every one
of them landed on a chart with no intraday history because nobody had edited a
constant. Configuration should hold *policy* (how many, how fresh), not the
answer.

So the universe is derived, in priority order:

1. **Core** — the configured mega-caps. A floor, never evicted: they anchor the
   sector comparisons and the market-session checks.
2. **Watchlist** — anything the operator is explicitly watching on an equity
   venue. An operator asking to watch something is the strongest possible signal
   that its bars should be live.
3. **Squeeze universe** — the short-interest names the scanner ranks, in its own
   order, so a name gets bars around the time it starts being interesting.

Capped, because Alpaca's bar endpoint is batched but not free, and because an
unbounded universe silently turns a 90-second poll into a paginating crawl.

Deliberately NOT intersected with the Nasdaq screener universe. The screener is
stored behind a market-cap and price floor, so absence from it means "small or
cheap", not "untradable" — and small is precisely what a short-squeeze scan is
looking at. Some derived names (OTC and foreign ordinaries) will return no bars;
that costs one slot in a batched request and is visible as an empty chart, which
is a far better failure than quietly dropping the small caps the scanners exist
to find.

Pure ranking (:func:`resolve_equity_universe`) is separated from I/O
(:func:`fetch_equity_universe`) so the ordering rules can be tested without a
database.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from platform_observability import get_logger

logger = get_logger(__name__)

#: Tickers the platform can actually carry end to end. Dots (BRK.B) break NATS
#: candle-subject tokenization, so they are excluded here exactly as they are in
#: the squeeze universe — one rule, two call sites.
_TICKER_RE = re.compile(r"^[A-Z0-9]{1,6}$")

_WATCHLIST_SQL = """
SELECT DISTINCT symbol
FROM market_data.watchlist_entries
WHERE exchange = ANY(:equity_exchanges)
ORDER BY symbol
"""

_SQUEEZE_SQL = """
SELECT symbol
FROM market_data.equity_short_interest
WHERE settlement_date = (SELECT max(settlement_date) FROM market_data.equity_short_interest)
  AND days_to_cover >= :min_days_to_cover
  AND avg_daily_volume >= :min_avg_daily_volume
ORDER BY days_to_cover DESC
LIMIT :limit
"""


def _clean(symbols: Iterable[str]) -> list[str]:
    out: list[str] = []
    for raw in symbols:
        symbol = str(raw).strip().upper()
        if _TICKER_RE.fullmatch(symbol):
            out.append(symbol)
    return out


def resolve_equity_universe(
    *,
    core: Iterable[str],
    watchlist: Iterable[str] = (),
    squeeze: Iterable[str] = (),
    limit: int,
) -> list[str]:
    """Merge the sources in priority order, deduped and capped.

    Order is preserved rather than sorted: it is what the cap actually means.
    When the cap bites, it drops the least-earned names — the tail of the
    scanner ranking — never a core name and never something the operator asked
    to watch.
    """
    ordered: list[str] = []
    seen: set[str] = set()
    for group in (_clean(core), _clean(watchlist), _clean(squeeze)):
        for symbol in group:
            if symbol not in seen:
                seen.add(symbol)
                ordered.append(symbol)
    if limit > 0 and len(ordered) > limit:
        return ordered[:limit]
    return ordered


async def fetch_equity_universe(
    executor: AsyncExecutor,
    *,
    core: list[str],
    equity_exchanges: list[str],
    limit: int,
    squeeze_limit: int,
    min_days_to_cover: float,
    min_avg_daily_volume: int,
    follow_watchlist: bool = True,
    follow_squeeze: bool = True,
) -> list[str]:
    """Resolve the universe from live state. Never raises: on a query failure it
    logs and falls back to the core, because losing the mega-caps' bars is worse
    than missing a scanner name for one refresh."""
    watchlist: list[str] = []
    squeeze: list[str] = []

    if follow_watchlist:
        try:
            rows = await executor.execute(text(_WATCHLIST_SQL), {"equity_exchanges": equity_exchanges})
            watchlist = [str(r[0]) for r in rows.fetchall()]
        except Exception:
            logger.exception("equity_universe_watchlist_query_failed")

    if follow_squeeze:
        try:
            rows = await executor.execute(
                text(_SQUEEZE_SQL),
                {
                    "min_days_to_cover": min_days_to_cover,
                    "min_avg_daily_volume": min_avg_daily_volume,
                    "limit": squeeze_limit,
                },
            )
            squeeze = [str(r[0]) for r in rows.fetchall()]
        except Exception:
            logger.exception("equity_universe_squeeze_query_failed")

    resolved = resolve_equity_universe(core=core, watchlist=watchlist, squeeze=squeeze, limit=limit)
    logger.info(
        "equity_universe_resolved",
        total=len(resolved),
        core=len(core),
        watchlist=len(watchlist),
        squeeze=len(squeeze),
        capped=len(resolved) < len(set(_clean(core)) | set(_clean(watchlist)) | set(_clean(squeeze))),
    )
    return resolved
