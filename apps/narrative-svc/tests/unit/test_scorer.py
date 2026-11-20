"""TokenScorer -- turns stored token observations into scored snapshots."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from narrative_svc.models import Observation
from narrative_svc.scoring import RiskTier
from narrative_svc.scoring.scorer import TokenScorer
from narrative_svc.store import InMemoryFeatureStore


def _obs(tid: str, metric: str, val: float, day: int, meta: dict[str, Any] | None = None) -> Observation:
    ts = datetime(2026, 2, day, tzinfo=UTC)
    return Observation(
        source="coingecko",
        entity_type="token",
        entity_id=tid,
        metric=metric,
        value=val,
        observed_at=ts,
        ingested_at=ts,
        meta=meta or {},
    )


@pytest.mark.unit
async def test_score_computes_tier_and_score() -> None:
    store = InMemoryFeatureStore()
    big = {"symbol": "BIG", "name": "BigCoin"}
    await store.append(
        [
            _obs("bigcoin", "market_cap", 2_000_000_000.0, 1, big),
            _obs("bigcoin", "volume_24h", 400_000_000.0, 1, big),
            _obs("bigcoin", "price_change_24h", 0.10, 1, big),
            _obs("bigcoin", "fdv", 2_100_000_000.0, 1, big),
            _obs("bigcoin", "price", 100.0, 1, big),
            _obs("smallcoin", "market_cap", 10_000_000.0, 1),
            _obs("smallcoin", "volume_24h", 200_000.0, 1),
            _obs("smallcoin", "price_change_24h", 0.5, 1),
        ]
    )

    snaps = await TokenScorer(store).score(now=datetime(2026, 2, 1, tzinfo=UTC))
    by = {s.token_id: s for s in snaps}

    assert by["bigcoin"].risk_tier == RiskTier.LOW
    assert by["smallcoin"].risk_tier == RiskTier.HIGH
    assert 0.0 <= by["bigcoin"].score <= 1.0
    assert by["bigcoin"].symbol == "BIG"
    assert by["bigcoin"].evidence


@pytest.mark.unit
async def test_score_skips_tokens_without_core_metrics() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("ghost", "price", 1.0, 1)])  # no market_cap / volume

    snaps = await TokenScorer(store).score(now=datetime(2026, 2, 1, tzinfo=UTC))

    assert all(s.token_id != "ghost" for s in snaps)


@pytest.mark.unit
async def test_score_respects_point_in_time() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _obs("c", "market_cap", 1_000_000_000.0, 1),
            _obs("c", "volume_24h", 100_000_000.0, 1),
            _obs("c", "market_cap", 9_999.0, 5),  # future reading, must be excluded
        ]
    )

    snaps = await TokenScorer(store).score(now=datetime(2026, 2, 2, tzinfo=UTC))

    assert snaps[0].market_cap == 1_000_000_000.0


@pytest.mark.unit
async def test_score_carries_cmc_enrichment() -> None:
    store = InMemoryFeatureStore()
    m = {"symbol": "AAA", "name": "Alpha"}
    await store.append(
        [
            _obs("alpha", "market_cap", 2e9, 1, m),
            _obs("alpha", "volume_24h", 4e8, 1, m),
            _obs("alpha", "price_change_7d", 0.12, 1, m),
            _obs("alpha", "price_change_30d", -0.05, 1, m),
            _obs("alpha", "vc_backed", 2.0, 1, {**m, "funds": ["a16z-portfolio", "paradigm-portfolio"]}),
            _obs("alpha", "cex_listed", 1.0, 1, {**m, "exchanges": ["binance-listing"]}),
        ]
    )

    snap = await TokenScorer(store).score_one("alpha", datetime(2026, 2, 1, tzinfo=UTC))

    assert snap is not None
    f = snap.features
    assert f["momentum_7d"] == 0.12
    assert f["momentum_30d"] == -0.05
    assert f["vc_backed"] == 2.0
    assert f["cex_listed"] == 1.0


@pytest.mark.unit
async def test_score_carries_listing_signal() -> None:
    store = InMemoryFeatureStore()
    m = {"symbol": "AAA", "name": "Alpha"}
    await store.append(
        [
            _obs("alpha", "market_cap", 2e9, 20, m),
            _obs("alpha", "volume_24h", 4e8, 20, m),
            _obs("alpha", "num_market_pairs", 100.0, 1, m),  # before the 14d window
            _obs("alpha", "num_market_pairs", 120.0, 20, m),
            _obs("alpha", "cex_listed", 1.0, 20, m),  # gained a major-CEX tag in-window
        ]
    )

    snap = await TokenScorer(store).score_one("alpha", datetime(2026, 2, 20, tzinfo=UTC))

    assert snap is not None
    f = snap.features
    assert f["listing_breadth"] == 120.0
    assert f["listing_change"] == pytest.approx(0.2)
    assert f["new_listing"] == 1.0


@pytest.mark.unit
async def test_score_carries_dev_activity() -> None:
    store = InMemoryFeatureStore()
    m = {"symbol": "AAA", "name": "Alpha"}
    await store.append(
        [
            _obs("alpha", "market_cap", 2e9, 1, m),
            _obs("alpha", "volume_24h", 4e8, 1, m),
            _obs("alpha", "dev_commits_4w", 37.0, 1, m),
            _obs("alpha", "dev_stars", 5003.0, 1, m),
            _obs("alpha", "dev_contributors", 42.0, 1, m),
        ]
    )

    snap = await TokenScorer(store).score_one("alpha", datetime(2026, 2, 1, tzinfo=UTC))

    assert snap is not None
    assert snap.features["dev_commits_4w"] == 37.0
    assert snap.features["dev_stars"] == 5003.0
    assert snap.features["dev_contributors"] == 42.0


@pytest.mark.unit
async def test_score_carries_vc_fundraising() -> None:
    store = InMemoryFeatureStore()
    m = {"symbol": "AAA", "name": "Alpha"}
    vc = {"lead_investors": ["Paradigm", "Dragonfly"], "latest_round": "Series A"}
    await store.append(
        [
            _obs("alpha", "market_cap", 2e9, 1, m),
            _obs("alpha", "volume_24h", 4e8, 1, m),
            _obs("alpha", "vc_total_raised", 225_000_000.0, 1, vc),
            _obs("alpha", "vc_round_count", 3.0, 1, vc),
            _obs("alpha", "vc_latest_round_ms", 1_700_000_000_000.0, 1, vc),
        ]
    )

    snap = await TokenScorer(store).score_one("alpha", datetime(2026, 2, 1, tzinfo=UTC))

    assert snap is not None
    assert snap.features["vc_total_raised"] == 225_000_000.0
    assert snap.features["vc_round_count"] == 3.0
    assert snap.vc_backers == ["Paradigm", "Dragonfly"]  # named leads from meta
    assert snap.vc_latest_round == "Series A"


@pytest.mark.unit
async def test_score_carries_insider_allocation() -> None:
    store = InMemoryFeatureStore()
    m = {"symbol": "AAA", "name": "Alpha"}
    await store.append(
        [
            _obs("alpha", "market_cap", 2e9, 1, m),
            _obs("alpha", "volume_24h", 4e8, 1, m),
            _obs("alpha", "insider_allocation_pct", 44.47, 1, m),
        ]
    )

    snap = await TokenScorer(store).score_one("alpha", datetime(2026, 2, 1, tzinfo=UTC))

    assert snap is not None
    assert snap.features["insider_allocation_pct"] == 44.47


@pytest.mark.unit
async def test_imminent_unlock_activates_acute_risk() -> None:
    store = InMemoryFeatureStore()
    m = {"symbol": "AAA", "name": "Alpha"}
    now = datetime(2026, 2, 25, tzinfo=UTC)
    soon = int((now + timedelta(days=2)).timestamp())
    await store.append(
        [
            _obs("alpha", "market_cap", 2e9, 22, m),
            _obs("alpha", "volume_24h", 4e8, 22, m),
            # Fully circulating -> magnitude (FDV/MC + float) is ~0 on its own.
            _obs("alpha", "circulating_supply", 1_000_000.0, 22, m),
            _obs("alpha", "total_supply", 1_000_000.0, 22, m),
            _obs("alpha", "unlock_next_ts", float(soon), 22, m),
            _obs("alpha", "unlock_30d_tokens", 100_000.0, 22, m),  # 10% of float, in 2 days
        ]
    )

    snap = await TokenScorer(store).score_one("alpha", now)

    assert snap is not None
    assert snap.features["unlock_next_ts"] == float(soon)
    assert snap.features["unlock_30d_pct"] == pytest.approx(0.1)
    assert snap.unlock_risk >= 0.66  # imminent 10%-of-float unlock -> severe acute risk


@pytest.mark.unit
async def test_score_excludes_stablecoins_and_derivatives() -> None:
    store = InMemoryFeatureStore()
    usdt = {"symbol": "USDT", "name": "Tether"}
    uni = {"symbol": "UNI", "name": "Uniswap"}
    await store.append(
        [
            _obs("tether", "market_cap", 1e11, 1, usdt),
            _obs("tether", "volume_24h", 5e10, 1, usdt),
            _obs("uniswap", "market_cap", 2e9, 1, uni),
            _obs("uniswap", "volume_24h", 4e8, 1, uni),
        ]
    )

    ids = {s.token_id for s in await TokenScorer(store).score(now=datetime(2026, 2, 1, tzinfo=UTC))}

    assert "tether" not in ids  # stablecoin excluded
    assert "uniswap" in ids
