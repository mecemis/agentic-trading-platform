"""Unit tests for the live calibration monitor.

The behaviours that matter here are the ones that decide whether the measured
Brier score means anything:

* an incomplete forward window must resolve to "not yet", never to "the squeeze
  did not happen" — recording it as a miss would manufacture fake failures and
  quietly drag the measured skill down;
* the realised outcome is recorded even when there is no probability to score,
  so the heuristic mode can still be checked after the fact;
* the Brier score is the plain squared error, and it must reward confident
  correct calls over hedged ones.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from market_data_svc.squeeze.outcome_worker import brier_score, label_snapshot

_TS = datetime(2026, 1, 1, tzinfo=UTC)


class _StubExecutor:
    """Returns canned rows per SQL statement, in call order."""

    def __init__(self, *results: list[Any]) -> None:
        self._results = list(results)
        self.calls = 0

    async def execute(self, statement: Any, params: Any = None, /) -> list[Any]:
        result = self._results[min(self.calls, len(self._results) - 1)]
        self.calls += 1
        return result


def _candles(count: int, *, high: float = 100.0, low: float = 100.0) -> list[Any]:
    return [SimpleNamespace(open_time=_TS + timedelta(hours=i + 1), high=high, low=low) for i in range(count)]


def _oi(count: int, values: list[float] | None = None) -> list[Any]:
    series = values or [1000.0] * count
    return [SimpleNamespace(bucket=_TS + timedelta(hours=i), oi_usd=series[i]) for i in range(count)]


# --- Brier ------------------------------------------------------------------


@pytest.mark.unit
def test_brier_rewards_confident_correctness() -> None:
    assert brier_score(0.9, True) < brier_score(0.5, True) < brier_score(0.1, True)
    assert brier_score(0.1, False) < brier_score(0.5, False) < brier_score(0.9, False)


@pytest.mark.unit
def test_brier_is_squared_error() -> None:
    assert brier_score(0.25, True) == pytest.approx(0.5625)
    assert brier_score(0.25, False) == pytest.approx(0.0625)


# --- resolution -------------------------------------------------------------


@pytest.mark.unit
async def test_incomplete_forward_window_is_unresolved_not_a_miss() -> None:
    """Missing data must read as 'not yet', never as 'it did not happen'."""
    executor = _StubExecutor(_candles(10), _oi(25))  # only 10 of 24 hours present
    result = await label_snapshot(
        executor,
        exchange="binance",
        symbol="BTC-USDT",
        direction="short",
        ts=_TS,
        horizon=24,
        atr_pct=1.0,
        entry_close=100.0,
    )
    assert result is None


@pytest.mark.unit
async def test_missing_open_interest_is_unresolved() -> None:
    """The OI leg is half the label; without it there is nothing to decide."""
    executor = _StubExecutor(_candles(24), _oi(5))
    result = await label_snapshot(
        executor,
        exchange="binance",
        symbol="BTC-USDT",
        direction="short",
        ts=_TS,
        horizon=24,
        atr_pct=1.0,
        entry_close=100.0,
    )
    assert result is None


@pytest.mark.unit
async def test_resolves_a_squeeze_with_move_and_cover() -> None:
    candles = _candles(23) + [SimpleNamespace(open_time=_TS + timedelta(hours=24), high=120.0, low=100.0)]
    oi_values = [1000.0] * 24 + [900.0]
    executor = _StubExecutor(candles, _oi(25, oi_values))

    result = await label_snapshot(
        executor,
        exchange="binance",
        symbol="BTC-USDT",
        direction="short",
        ts=_TS,
        horizon=24,
        atr_pct=1.0,
        entry_close=100.0,
    )
    assert result is not None
    realized, max_move, oi_drop = result
    assert realized is True
    assert max_move == pytest.approx(20.0)
    assert oi_drop == pytest.approx(10.0)


@pytest.mark.unit
async def test_big_move_without_deleveraging_resolves_to_false() -> None:
    """A rally is not a squeeze. The OI condition is the whole discriminator."""
    candles = _candles(23) + [SimpleNamespace(open_time=_TS + timedelta(hours=24), high=120.0, low=100.0)]
    executor = _StubExecutor(candles, _oi(25))  # OI flat throughout

    result = await label_snapshot(
        executor,
        exchange="binance",
        symbol="BTC-USDT",
        direction="short",
        ts=_TS,
        horizon=24,
        atr_pct=1.0,
        entry_close=100.0,
    )
    assert result is not None
    assert result[0] is False
