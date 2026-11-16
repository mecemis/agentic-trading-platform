"""Running the screen at past dates, so there is something to score.

Live, the screen produces one ranking a day and the record grows at one day a
day. That is the honest record, and it is also useless for a year. This module
reconstructs what the screen WOULD have said on past dates, using only what was
public then, so the validation contract can be answered now rather than in 2027.

Everything about a historical run is already point-in-time except one number,
and that one is the reason this module is careful.

**Market capitalisation is not stored historically in either market.** The
Nasdaq screener figure is current-only and ``bist_daily.piyasa_degeri`` is NULL
for every session. So a past cap is reconstructed as the share count that was
public then times the price on the day.

That reconstruction is only valid while no split has happened since: a split
multiplies the modern share count and divides the adjusted price, and across
time the two do not cancel. Rather than assume, :func:`usable_symbols`
**validates each symbol against its known current capitalisation** — derive the
cap today the same way and compare it to the one the exchange publishes. A
symbol whose derivation reproduces today's figure has a clean split history and
can be trusted backwards; one that does not is dropped and counted.

That check is the whole reason this is defensible. Without it the backtest would
silently mis-size a subset of companies by whole split factors, and a mis-sized
company is a mis-priced one — which lands it at the top or bottom of a value
ranking rather than merely adding noise.

BIST is not backtested here. Its share counts are not in the statement store
under the industrial mapping, so the same reconstruction has nothing to stand
on, and inventing one would be worse than reporting the gap.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from market_data_svc.value_screen import repository
from platform_observability import get_logger

logger = get_logger(__name__)

#: How far the derived cap may sit from the published one and still count as a
#: clean split history. Loose enough for the share count being a quarter stale,
#: tight enough that a 2:1 split (100% error) can never pass.
CAP_TOLERANCE = 0.25

#: Calendar days between historical runs. Monthly: the screen rebalances monthly
#: by design, and running it more often would produce overlapping horizons that
#: look like independent evidence and are not.
REBALANCE_DAYS = 30


async def usable_symbols(session: Any, *, today: date) -> tuple[set[str], dict[str, int]]:
    """Symbols whose historical capitalisation can be reconstructed.

    The test is empirical, not assumed: derive today's cap the same way a past
    cap would be derived, and keep the symbols that reproduce the published
    figure. See the module docstring for why the failures matter.
    """
    derived = await repository.historical_caps(session, as_of=today)
    profiles = await repository.us_profiles(session)

    keep: set[str] = set()
    rejected = 0
    unknown = 0
    for symbol, row in derived.items():
        published = profiles.get(symbol, {}).get("market_cap")
        if published is None or float(published) <= 0:
            unknown += 1
            continue
        error = abs(float(row["market_cap"]) / float(published) - 1.0)
        if error <= CAP_TOLERANCE:
            keep.add(symbol)
        else:
            rejected += 1

    stats = {"usable": len(keep), "rejected": rejected, "no_published_cap": unknown}
    logger.info("value_backtest_universe", **stats)
    return keep, stats


def rebalance_dates(*, first: date, last: date, step_days: int = REBALANCE_DAYS) -> list[date]:
    """Monthly run dates across the available history, oldest first."""
    if first > last:
        return []
    out: list[date] = []
    cursor = first
    while cursor <= last:
        out.append(cursor)
        cursor += timedelta(days=step_days)
    return out


async def historical_profiles(session: Any, *, as_of: date, usable: set[str]) -> dict[str, dict[str, Any]]:
    """The US profile table as it would have looked, for the trustworthy symbols.

    Sector and name are taken as they are today — a company's sector does not
    move, and a name change does not alter what was ranked. Only the SIZE is
    reconstructed, because only the size moves with the price.

    The liquidity gate reads today's dollar volume in a historical run, and that
    is a known, stated limitation: a company that is liquid now but was not then
    would have been gated out at the time. It biases toward including names, so
    the backtest's universe is if anything wider than the tradable one.
    """
    caps = await repository.historical_caps(session, as_of=as_of)
    current = await repository.us_profiles(session)

    out: dict[str, dict[str, Any]] = {}
    for symbol in usable:
        row = caps.get(symbol)
        base = current.get(symbol)
        if row is None or base is None:
            continue
        out[symbol] = {
            **base,
            "market_cap": row["market_cap"],
            "last_sale": row["price"],
        }
    return out
