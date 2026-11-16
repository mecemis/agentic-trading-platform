"""The equity squeeze scan must read the SPLIT-adjusted series.

Why this file exists: the scan measures price excursions — ATR, realised vol,
distance to the 250-session high, the tape, and the conditional move size over
~900 sessions. It originally read the raw candles the trading path keeps, where
a 4:1 split is a -75% single-day print that inflates ATR, fabricates events and
can mark the tape "fired" on arithmetic alone.

The correction has to be split-only, not total-return. A dividend gap is a real
print — the short owes the dividend, a stop sees the drop — so adjusting it away
would understate exactly the downside excursions this scan measures, and would
pull every high-yielder artificially close to its own 250-session high.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from market_data_svc.squeeze import service
from market_data_svc.squeeze.logic import SqueezeComputationError


def _row(day: int, close: float) -> dict[str, Any]:
    return {
        "trade_date": date(2026, 8, day),
        "open": close - 1,
        "high": close + 2,
        "low": close - 2,
        "close": close,
        "volume": 1_000_000,
    }


@pytest.mark.unit
def test_the_basis_is_split_not_total_return() -> None:
    """Pinned as a constant test because the two bases are a one-word change
    with no visible symptom until a dividend season quietly flattens the tape."""
    assert service.EQUITY_PRICE_BASIS == "split"


@pytest.mark.unit
def test_an_adjusted_row_becomes_a_candle_without_inventing_fields() -> None:
    candle = service._adjusted_row_to_candle(_row(17, 50.0))
    assert candle.open_time == datetime(2026, 8, 17, tzinfo=UTC)
    assert candle.close == 50.0
    # Derived, not stored: the adjusted series keeps share volume and the read
    # only wants a dollar figure as a liquidity proxy.
    assert candle.quote_volume == pytest.approx(50.0 * 1_000_000)
    # No equity analogue — left at zero rather than fabricated.
    assert candle.trade_count == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_read_asks_for_the_split_series(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_ohlcv(executor, *, symbol, since, adjustment):
        captured["symbol"] = symbol
        captured["adjustment"] = adjustment
        captured["since"] = since
        return [_row(d, 40.0 + d) for d in range(1, 29)]

    async def no_short_interest(executor, *, symbol):
        return []

    async def no_short_volume(executor, *, symbol, since):
        return []

    monkeypatch.setattr(service.equity_sector_repository, "fetch_ohlcv", fake_ohlcv)
    monkeypatch.setattr(service.equity_repository, "fetch_short_interest_history", no_short_interest)
    monkeypatch.setattr(service.equity_repository, "fetch_short_volume_window", no_short_volume)

    with pytest.raises(SqueezeComputationError):
        # 28 bars is below MIN_CANDLES — the point here is the REQUEST, and the
        # refusal proves the read got that far without touching raw candles.
        await service.score_equity_symbol(
            object(), symbol="IEP", exchange="alpaca", direction="short", now=datetime(2026, 8, 19, tzinfo=UTC)
        )
    assert captured["adjustment"] == "split"
    assert captured["symbol"] == "IEP"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_missing_adjusted_series_is_refused_not_backfilled_from_raw(monkeypatch) -> None:
    """Falling back to the raw candles would silently mix two price bases inside
    one scan — worse than a skipped row, because the row would look normal."""

    async def empty(executor, *, symbol, since, adjustment):
        return []

    monkeypatch.setattr(service.equity_sector_repository, "fetch_ohlcv", empty)

    with pytest.raises(SqueezeComputationError) as exc:
        await service.score_equity_symbol(
            object(), symbol="NOPE", exchange="alpaca", direction="short", now=datetime(2026, 8, 19, tzinfo=UTC)
        )
    message = str(exc.value)
    assert "split" in message and "NOPE" in message
