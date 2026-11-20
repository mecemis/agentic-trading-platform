"""CEX listing-breadth signal.

A token's *listing breadth* (number of market pairs across venues, from CoinMarketCap)
and its change over time is a liquidity/access signal: access expanding as more venues
list it = attention arriving. A token newly gaining a major-CEX tag within the window
is a confirmation flag. Honest scope: a *confirmation/context* signal, not alpha — the
listing pop itself is too fast for our horizon. Degrades to neutral on thin history.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from narrative_svc.store.base import FeatureStore


@dataclass(frozen=True)
class ListingSignal:
    breadth: float  # latest num_market_pairs (count of market pairs across venues)
    breadth_change: float  # Δ over the window as a fraction (earliest-in-window baseline)
    is_new_listing: bool  # gained a major-CEX tag within the window (and was tracked before)


async def _latest(store: FeatureStore, token_id: str, metric: str, as_of: datetime) -> float | None:
    obs = await store.latest("token", token_id, metric, as_of=as_of)
    return obs.value if obs else None


async def _baseline(store: FeatureStore, token_id: str, metric: str, then: datetime, now: datetime) -> float | None:
    """Value at the window start, or the earliest point in-window if history is
    shorter than the window — so the signal works before a full window accrues."""
    at_then = await store.latest("token", token_id, metric, as_of=then)
    if at_then is not None:
        return at_then.value
    series = await store.history("token", token_id, metric, since=then, until=now)
    return series[0].value if series else None


async def listing_signal(store: FeatureStore, token_id: str, now: datetime, *, window_days: int = 14) -> ListingSignal:
    then = now - timedelta(days=window_days)

    breadth = await _latest(store, token_id, "num_market_pairs", now) or 0.0
    breadth_then = await _baseline(store, token_id, "num_market_pairs", then, now)
    breadth_change = (breadth / breadth_then - 1.0) if breadth_then else 0.0

    cex_now = await store.latest("token", token_id, "cex_listed", as_of=now)
    cex_then = await store.latest("token", token_id, "cex_listed", as_of=then)
    # Only call it "new" if we were already tracking the token before the window —
    # otherwise a token first seen mid-window would look falsely newly-listed.
    tracked_before = await store.latest("token", token_id, "num_market_pairs", as_of=then) is not None
    is_new_listing = cex_now is not None and cex_then is None and tracked_before

    return ListingSignal(breadth=breadth, breadth_change=breadth_change, is_new_listing=is_new_listing)
