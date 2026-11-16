"""Unit tests for the measured (not borrowed) equity conditional move.

The crypto magnitude scales multiples measured across seven perpetuals. Carrying
those onto a US equity would quietly assert that a 2x-ATR move means the same
thing in a market with overnight gaps and a session close. So the equity cell is
measured from the symbol's own history, and these tests pin the two ways that
can go wrong: borrowing when it should refuse, and reporting a distribution
computed from too little history.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.candle_query import CandleRow
from market_data_svc.squeeze.equity_magnitude import (
    MIN_OBSERVATIONS,
    measure_expected_move,
    measured_move_payload,
)

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _candles(count: int, *, jump_every: int | None = None, jump_pct: float = 12.0) -> list[CandleRow]:
    """Flat bars, optionally with a periodic upward spike to create events."""
    rows: list[CandleRow] = []
    price = 20.0
    for i in range(count):
        high = price * (1.0 + jump_pct / 100.0) if (jump_every and i % jump_every == 0) else price + 0.05
        rows.append(
            CandleRow(
                open_time=_T0 + timedelta(days=i),
                open=price,
                high=high,
                low=price - 0.05,
                close=price,
                volume=1_000_000.0,
                quote_volume=20_000_000.0,
                trade_count=5_000,
            )
        )
    return rows


@pytest.mark.unit
def test_returns_nothing_rather_than_borrowing_when_history_is_short() -> None:
    assert measure_expected_move(_candles(50, jump_every=5), direction="short", atr_pct=3.0, horizon_bars=1) is None


@pytest.mark.unit
def test_returns_nothing_without_an_atr() -> None:
    assert measure_expected_move(_candles(400), direction="short", atr_pct=None, horizon_bars=1) is None


@pytest.mark.unit
def test_measures_the_conditional_distribution_from_the_symbol_s_own_bars() -> None:
    move = measure_expected_move(_candles(400, jump_every=5), direction="short", atr_pct=3.0, horizon_bars=1)
    assert move is not None
    # Threshold is max(2 x 3%, 5%) = 6%; the spikes are 12%, so they qualify and
    # the ordinary bars do not.
    assert move.threshold_pct == pytest.approx(6.0)
    assert move.typical_pct >= move.threshold_pct
    assert move.quiet_pct < move.threshold_pct
    assert move.low_pct <= move.typical_pct <= move.high_pct
    assert move.sample_size >= MIN_OBSERVATIONS // 10


@pytest.mark.unit
def test_a_symbol_that_never_qualifies_reports_nothing_rather_than_zero() -> None:
    """No event in the history is not "a typical move of 0%" — it is an absence
    of measurement, and the cell has to stay empty."""
    assert measure_expected_move(_candles(400), direction="short", atr_pct=3.0, horizon_bars=1) is None


@pytest.mark.unit
def test_payload_is_never_flagged_extrapolated_because_it_cannot_be() -> None:
    """The crypto cell extrapolates a panel multiple onto an unusual symbol. This
    one is that symbol's own history or it is nothing, so the flag is always
    false — and present, so the client renders both scans the same way."""
    payload = measured_move_payload(_candles(400, jump_every=5), direction="short", atr_pct=3.0, horizon_bars=1)
    assert payload is not None
    assert payload["extrapolated"] is False
    assert "Do NOT multiply by the probability" in str(payload["disclaimer"])


@pytest.mark.unit
def test_direction_orients_the_measurement() -> None:
    """The spikes are upward: they are events for the short read and nothing for
    the long one."""
    candles = _candles(400, jump_every=5)
    assert measure_expected_move(candles, direction="short", atr_pct=3.0, horizon_bars=1) is not None
    assert measure_expected_move(candles, direction="long", atr_pct=3.0, horizon_bars=1) is None
