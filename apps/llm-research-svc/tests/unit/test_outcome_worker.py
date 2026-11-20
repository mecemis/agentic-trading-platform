"""Unit tests for the outcome labeler (calibration worker)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from llm_research_svc.outcome_worker import OutcomeWorker
from llm_research_svc.store.base import OutcomeRecord


class _FakeStore:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.recorded: list[OutcomeRecord] = []

    async def signals_needing_outcomes(self, *, horizon_hours: int) -> list[dict[str, Any]]:
        return self._rows

    async def record_outcome(self, outcome: OutcomeRecord) -> None:
        self.recorded.append(outcome)


def _row(signal_id="s1", symbols=("SOL-USDT",), confidence=0.8) -> dict[str, Any]:
    now = datetime(2026, 7, 1, tzinfo=UTC)
    return {
        "signal_id": signal_id,
        "event_type": "exchange_halt",
        "symbols": list(symbols),
        "confidence": confidence,
        "observed_at": now,
        "as_of": now,
    }


async def _fetch_adverse(symbol, start, end):  # noqa: ANN001
    return (100.0, 93.0)  # -7% -> adverse at 5% threshold


async def _fetch_calm(symbol, start, end):  # noqa: ANN001
    return (100.0, 99.0)  # -1% -> not adverse


async def _fetch_none(symbol, start, end):  # noqa: ANN001
    return None


async def test_labels_adverse_move_with_small_brier():
    store = _FakeStore([_row(confidence=0.8)])
    worker = OutcomeWorker(store=store, price_fetcher=_fetch_adverse, horizon_hours=24, adverse_threshold_pct=0.05)

    count = await worker.run_once()

    assert count == 1
    rec = store.recorded[0]
    assert rec.scoreable is True
    assert rec.adverse is True
    assert rec.brier == pytest.approx(0.04)  # (0.8 - 1)^2
    assert rec.realized_return == pytest.approx(-0.07)


async def test_labels_calm_as_non_adverse():
    store = _FakeStore([_row(confidence=0.8)])
    worker = OutcomeWorker(store=store, price_fetcher=_fetch_calm, horizon_hours=24, adverse_threshold_pct=0.05)

    await worker.run_once()

    rec = store.recorded[0]
    assert rec.scoreable is True
    assert rec.adverse is False
    assert rec.brier == pytest.approx(0.64)  # (0.8 - 0)^2


async def test_missing_price_data_is_unscoreable_not_fabricated():
    # No candle data over the horizon -> we CANNOT say "nothing happened".
    # Record a terminal, unscoreable row with NULL metrics instead of adverse=False.
    store = _FakeStore([_row(confidence=0.6)])
    worker = OutcomeWorker(store=store, price_fetcher=_fetch_none, horizon_hours=24, adverse_threshold_pct=0.05)

    await worker.run_once()

    rec = store.recorded[0]
    assert rec.scoreable is False
    assert rec.adverse is None
    assert rec.brier is None
    assert rec.realized_return is None


async def test_no_symbol_is_unscoreable_without_price_lookup():
    # Macro/regulatory events with no symbol can't be priced -> unscoreable,
    # and we must not even attempt a price fetch.
    store = _FakeStore([_row(symbols=())])

    async def _boom(symbol, start, end):  # noqa: ANN001
        raise AssertionError("should not fetch price when there is no symbol")

    worker = OutcomeWorker(store=store, price_fetcher=_boom, horizon_hours=24, adverse_threshold_pct=0.05)

    count = await worker.run_once()

    assert count == 1  # still terminal, so it leaves the pending set
    rec = store.recorded[0]
    assert rec.scoreable is False
    assert rec.adverse is None
    assert rec.brier is None
