"""Which US equities the squeeze scan covers.

Derived from the short-interest feed itself rather than configured. The live
Alpaca universe is 29 mega-caps whose short interest is around 1% of float; a
short-squeeze scan over that list would report "quiet" forever and be perfectly
useless while looking perfectly healthy. The names that matter are the ones with
a large position to buy back relative to how much volume trades, and the feed
already says which those are.

Two floors, both deliberate:

* ``min_days_to_cover`` is the point of the whole scan — a short position that
  clears in an afternoon cannot be squeezed.
* ``min_avg_daily_volume`` keeps out names where the price series itself is
  unusable. Without it the top of the ranking fills with illiquid tickers whose
  days-to-cover is high because the denominator is nearly zero, which is a
  liquidity fact rather than a squeeze setup.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.equity_short import repository
from market_data_svc.equity_short.finra import LISTED_MARKET_CLASSES
from platform_observability import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class UniverseMember:
    symbol: str
    days_to_cover: float
    short_qty: int
    avg_daily_volume: int


async def derive_universe(
    executor: AsyncExecutor,
    *,
    limit: int,
    min_days_to_cover: float,
    min_avg_daily_volume: int,
    settlement_date: date | None = None,
) -> list[UniverseMember]:
    """Top ``limit`` names by days-to-cover at the newest stored settlement.

    Returns an empty list when no short interest has been ingested yet, which is
    the normal cold-start state — the caller must treat it as "not ready", never
    as "no candidates".
    """
    settlement = settlement_date or await repository.latest_settlement_date(executor)
    if settlement is None:
        return []
    rows = await repository.fetch_universe(
        executor,
        settlement_date=settlement,
        market_classes=sorted(LISTED_MARKET_CLASSES),
        min_days_to_cover=min_days_to_cover,
        min_avg_daily_volume=min_avg_daily_volume,
        limit=limit,
    )
    members = [
        UniverseMember(
            symbol=str(row["symbol"]),
            days_to_cover=float(row["days_to_cover"] or 0.0),
            short_qty=int(row["short_qty"] or 0),
            avg_daily_volume=int(row["avg_daily_volume"] or 0),
        )
        for row in rows
        # Dotted tickers (BRK.B) break NATS candle-subject tokenization, the
        # same exclusion the live equity adapter makes.
        if "." not in str(row["symbol"])
    ]
    logger.info(
        "equity_squeeze_universe_derived",
        settlement=settlement.isoformat(),
        members=len(members),
        weakest_dtc=round(members[-1].days_to_cover, 2) if members else None,
    )
    return members


#: How long a dependent worker waits for the universe to become non-empty before
#: giving up and running anyway. The FINRA pull and its consumers all start
#: together, and the first pull takes ~25s — long enough that both consumers
#: found an empty universe, skipped, and then did nothing for a full hour.
UNIVERSE_GRACE_S = 300.0
UNIVERSE_POLL_S = 10.0


async def wait_for_universe(
    source: Callable[[], Awaitable[list[str]]],
    *,
    worker: str,
    grace_s: float = UNIVERSE_GRACE_S,
    poll_s: float = UNIVERSE_POLL_S,
) -> list[str]:
    """Block until the derived universe is non-empty, or the grace expires.

    Bounded rather than infinite for the same reason the crypto scorer bounds
    its own wait: a FINRA outage should delay the first cycle, not cancel it
    forever. Returning empty after the grace lets the caller log the skip, which
    is how a permanently empty universe becomes visible instead of silent.
    """
    waited = 0.0
    while waited < grace_s:
        try:
            members = await source()
        except Exception as exc:  # noqa: BLE001 — a transient DB error must not end the wait
            logger.warning("equity_universe_wait_failed", worker=worker, error=str(exc))
            members = []
        if members:
            if waited:
                logger.info("equity_universe_ready", worker=worker, waited_s=waited, members=len(members))
            return members
        await asyncio.sleep(poll_s)
        waited += poll_s
    logger.warning("equity_universe_still_empty", worker=worker, waited_s=waited)
    return []
