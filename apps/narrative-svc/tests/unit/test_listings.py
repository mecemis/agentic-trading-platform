"""CEX listing-breadth signal -- access/attention from market-pair count + tags.

Listing breadth (number of market pairs across venues) and its change over time is
a liquidity/access signal; a token newly gaining a major-CEX tag is a confirmation.
Pure, point-in-time, degrades to neutral on thin history.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from narrative_svc.models import Observation
from narrative_svc.narrative.listings import listing_signal
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 6, 21, tzinfo=UTC)
_THEN = _NOW - timedelta(days=14)


def _ob(tid: str, metric: str, value: float, when: datetime) -> Observation:
    return Observation(
        source="coinmarketcap",
        entity_type="token",
        entity_id=tid,
        metric=metric,
        value=value,
        observed_at=when,
        ingested_at=when,
        meta={},
    )


@pytest.mark.unit
async def test_breadth_and_change() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _ob("alpha", "num_market_pairs", 100.0, _THEN),
            _ob("alpha", "num_market_pairs", 120.0, _NOW),
        ]
    )

    sig = await listing_signal(store, "alpha", _NOW, window_days=14)

    assert sig.breadth == 120.0
    assert sig.breadth_change == pytest.approx(0.2)  # 100 -> 120
    assert sig.is_new_listing is False


@pytest.mark.unit
async def test_new_major_listing_detected() -> None:
    store = InMemoryFeatureStore()
    # tracked before the window (had breadth), no CEX tag then, now has one
    await store.append(
        [
            _ob("beta", "num_market_pairs", 50.0, _THEN),
            _ob("beta", "num_market_pairs", 80.0, _NOW),
            _ob("beta", "cex_listed", 1.0, _NOW),
        ]
    )

    sig = await listing_signal(store, "beta", _NOW, window_days=14)

    assert sig.is_new_listing is True


@pytest.mark.unit
async def test_no_false_new_listing_for_untracked_token() -> None:
    store = InMemoryFeatureStore()
    # only a "now" reading -> we weren't tracking it before, so don't claim "new"
    await store.append(
        [
            _ob("gamma", "num_market_pairs", 80.0, _NOW),
            _ob("gamma", "cex_listed", 1.0, _NOW),
        ]
    )

    sig = await listing_signal(store, "gamma", _NOW, window_days=14)

    assert sig.is_new_listing is False
    assert sig.breadth_change == 0.0  # thin history -> neutral


@pytest.mark.unit
async def test_missing_breadth_is_zero() -> None:
    sig = await listing_signal(InMemoryFeatureStore(), "ghost", _NOW)
    assert sig.breadth == 0.0
    assert sig.breadth_change == 0.0
    assert sig.is_new_listing is False
