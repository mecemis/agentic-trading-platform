"""Calibration worker tests — hit rules, unscoreable reasons, due-ness, idempotency."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from llm_research_svc.news.calibration import (
    HORIZON_HOURS,
    NewsCalibrationWorker,
    OutcomeRow,
    direction_hit,
)
from llm_research_svc.news.models import AnalysisDirection, ImpactHorizon

NOW = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)
UNIVERSE = ["BTC-USDT", "ETH-USDT"]


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Clock:
        def now(self) -> datetime:
            return NOW

    monkeypatch.setattr("llm_research_svc.news.calibration.get_clock", lambda: _Clock())


@pytest.mark.unit
class TestDirectionHit:
    def test_bullish_hits_on_positive_return(self) -> None:
        assert direction_hit(AnalysisDirection.BULLISH, 0.02) is True
        assert direction_hit(AnalysisDirection.STRONGLY_BULLISH, -0.02) is False

    def test_bearish_hits_on_negative_return(self) -> None:
        assert direction_hit(AnalysisDirection.BEARISH, -0.02) is True
        assert direction_hit(AnalysisDirection.STRONGLY_BEARISH, 0.02) is False

    def test_non_directional_is_unscoreable(self) -> None:
        assert direction_hit(AnalysisDirection.NEUTRAL, 0.05) is None
        assert direction_hit(AnalysisDirection.UNCERTAIN, -0.05) is None


class FakeCalibrationStore:
    """Pending/record surface of PostgresNewsStore."""

    def __init__(self) -> None:
        self.pending: list[dict[str, Any]] = []
        self.recorded: list[OutcomeRow] = []
        self.verdicts: dict[str, str] = {}

    async def analyses_needing_outcomes(self, *, limit: int = 200):
        return self.pending

    async def analysis_operator_verdict(self, analysis_id: str):
        return self.verdicts.get(analysis_id)

    async def record_analysis_outcome(self, row: OutcomeRow) -> bool:
        if any(r.analysis_id == row.analysis_id and r.asset == row.asset for r in self.recorded):
            return False
        self.recorded.append(row)
        return True


@dataclass
class FakePrices:
    """(symbol, iso-hour) -> close. Missing -> None."""

    prices: dict[tuple[str, str], float] = field(default_factory=dict)

    async def __call__(self, symbol: str, at: datetime) -> float | None:
        return self.prices.get((symbol, at.isoformat()))


def _impact(direction: str = "bullish", horizon: str = "intraday", confidence: float = 0.8) -> dict[str, Any]:
    return {"symbol": "BTC", "direction": direction, "impact_horizon": horizon, "confidence": confidence}


def _pending(
    *impacts: dict[str, Any],
    completed_hours_ago: int = 30,
    labeled: list[str] | None = None,
) -> dict[str, Any]:
    anchored = NOW - timedelta(hours=completed_hours_ago)
    return {
        "analysis_id": str(uuid.uuid4()),
        "article_id": str(uuid.uuid4()),
        "completed_at": anchored,
        "result": {"primary_assets": list(impacts)},
        "labeled_assets": labeled or [],
    }


def _worker(store: FakeCalibrationStore, prices: FakePrices) -> NewsCalibrationWorker:
    return NewsCalibrationWorker(store=store, price_at=prices, universe=UNIVERSE)  # type: ignore[arg-type]


def _price_key(pending: dict[str, Any], horizon: ImpactHorizon, *, end: bool) -> tuple[str, str]:
    anchored: datetime = pending["completed_at"]
    at = anchored + timedelta(hours=HORIZON_HOURS[horizon]) if end else anchored
    return ("BTC-USDT", at.isoformat())


@pytest.mark.unit
class TestNewsCalibrationWorker:
    async def test_scores_matured_bullish_hit(self) -> None:
        store = FakeCalibrationStore()
        pending = _pending(_impact("bullish", "intraday", 0.8))
        store.pending.append(pending)
        store.verdicts[pending["analysis_id"]] = "correct"
        prices = FakePrices()
        prices.prices[_price_key(pending, ImpactHorizon.INTRADAY, end=False)] = 100.0
        prices.prices[_price_key(pending, ImpactHorizon.INTRADAY, end=True)] = 103.0
        assert await _worker(store, prices).run_once() == 1
        (row,) = store.recorded
        assert row.scoreable and row.direction_hit is True
        assert row.realized_return == pytest.approx(0.03)
        assert row.brier == pytest.approx((0.8 - 1.0) ** 2)
        assert row.operator_verdict == "correct"

    async def test_bearish_miss_scores_against_confidence(self) -> None:
        store = FakeCalibrationStore()
        pending = _pending(_impact("bearish", "intraday", 0.9))
        store.pending.append(pending)
        prices = FakePrices()
        prices.prices[_price_key(pending, ImpactHorizon.INTRADAY, end=False)] = 100.0
        prices.prices[_price_key(pending, ImpactHorizon.INTRADAY, end=True)] = 101.0
        await _worker(store, prices).run_once()
        (row,) = store.recorded
        assert row.direction_hit is False
        assert row.brier == pytest.approx(0.81)

    async def test_not_yet_matured_is_skipped(self) -> None:
        store = FakeCalibrationStore()
        store.pending.append(_pending(_impact("bullish", "weeks_1_2"), completed_hours_ago=30))
        assert await _worker(store, FakePrices()).run_once() == 0

    async def test_neutral_recorded_unscoreable(self) -> None:
        store = FakeCalibrationStore()
        store.pending.append(_pending(_impact("neutral", "intraday")))
        await _worker(store, FakePrices()).run_once()
        (row,) = store.recorded
        assert row.scoreable is False and row.unscoreable_reason == "non_directional"

    async def test_out_of_universe_asset_unscoreable(self) -> None:
        store = FakeCalibrationStore()
        impact = {**_impact("bullish", "intraday"), "symbol": "DOGE"}
        store.pending.append(_pending(impact))
        await _worker(store, FakePrices()).run_once()
        (row,) = store.recorded
        assert row.unscoreable_reason == "no_platform_pair" and row.symbol is None

    async def test_missing_prices_unscoreable(self) -> None:
        store = FakeCalibrationStore()
        store.pending.append(_pending(_impact("bullish", "intraday")))
        await _worker(store, FakePrices()).run_once()
        (row,) = store.recorded
        assert row.unscoreable_reason == "no_price_data"

    async def test_already_labeled_asset_is_skipped(self) -> None:
        store = FakeCalibrationStore()
        store.pending.append(_pending(_impact("bullish", "intraday"), labeled=["BTC"]))
        assert await _worker(store, FakePrices()).run_once() == 0

    async def test_malformed_stored_impact_is_unscoreable_not_fatal(self) -> None:
        store = FakeCalibrationStore()
        impact = {"symbol": "BTC", "direction": "moon", "impact_horizon": "someday", "confidence": 0.5}
        store.pending.append(_pending(impact))
        assert await _worker(store, FakePrices()).run_once() == 1
        (row,) = store.recorded
        assert row.scoreable is False
