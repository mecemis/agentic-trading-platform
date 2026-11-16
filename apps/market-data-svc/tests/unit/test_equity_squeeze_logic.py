"""Unit tests for the US-equity squeeze core.

Priorities, in order:

1. **The declared absences.** Equities have no borrow-fee feed and no float, and
   the crypto scan weights carry cost at 0.24. If those absences ever stop being
   stated on every read, an equity row starts looking as well-evidenced as a
   crypto one, which it is not.
2. **Both halves of the evidence.** Short interest is up to two weeks old; Reg
   SHO short volume is one session behind. A read that scores well on the stale
   half alone must not reach the top band.
3. **The ladder means days, not price.** An equity short has no liquidation
   price, and rendering ADV-days on a price axis would silently relabel it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from market_data_svc.candle_query import CandleRow
from market_data_svc.squeeze.equity_logic import (
    MIN_CANDLES,
    ShortInterestSnapshot,
    ShortVolumePoint,
    compute_equity_squeeze_read,
    model_cover_ladder,
)
from market_data_svc.squeeze.logic import SqueezeComputationError

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _candles(count: int = 300, *, start: float = 20.0, drift: float = 0.0, spread: float = 0.4) -> list[CandleRow]:
    rows: list[CandleRow] = []
    price = start
    for i in range(count):
        price = price * (1.0 + drift)
        rows.append(
            CandleRow(
                open_time=_T0 + timedelta(days=i),
                open=price,
                high=price + spread,
                low=price - spread,
                close=price,
                volume=1_000_000.0,
                quote_volume=1_000_000.0 * price,
                trade_count=5_000,
            )
        )
    return rows


def _snapshot(**overrides) -> ShortInterestSnapshot:
    base = {
        "settlement_date": date(2026, 7, 31),
        "short_qty": 40_000_000,
        "previous_short_qty": 35_000_000,
        "avg_daily_volume": 4_000_000,
        "days_to_cover": 10.0,
        "change_pct": 14.3,
    }
    base.update(overrides)
    return ShortInterestSnapshot(**base)


def _short_volume(count: int = 20, *, ratio: float = 0.4) -> list[ShortVolumePoint]:
    return [
        ShortVolumePoint(
            trade_date=date(2026, 7, 1) + timedelta(days=i),
            short_volume=int(1_000_000 * ratio),
            short_exempt_volume=0,
            total_volume=1_000_000,
        )
        for i in range(count)
    ]


@pytest.mark.unit
def test_every_equity_read_declares_the_missing_borrow_cost_and_float() -> None:
    """The crypto scan gives 0.24 of its weight to carry cost. Equities have no
    free borrow feed at all, and a reader comparing the two tabs has to be told."""
    read = compute_equity_squeeze_read(_candles(), _snapshot(), _short_volume(), direction="short")
    joined = " ".join(read.notes)
    assert "borrow cost" in joined
    assert "float" in joined


@pytest.mark.unit
def test_days_to_cover_drives_the_crowding_component() -> None:
    heavy = compute_equity_squeeze_read(_candles(), _snapshot(days_to_cover=12.0), _short_volume(), direction="short")
    light = compute_equity_squeeze_read(_candles(), _snapshot(days_to_cover=0.5), _short_volume(), direction="short")
    assert heavy.score > light.score
    assert any("days of average volume" in c.note for c in heavy.components)


@pytest.mark.unit
def test_shorts_already_covering_argue_against_the_read() -> None:
    """A falling short position is the setup unwinding. Scoring it as neutral
    would let a position that is already being bought back rank as fuel."""
    read = compute_equity_squeeze_read(_candles(), _snapshot(change_pct=-20.0), _short_volume(), direction="short")
    trend = next(c for c in read.components if c.key == "short_interest_trend")
    assert trend.value < 0
    assert "down" in trend.note


@pytest.mark.unit
def test_stale_short_interest_alone_cannot_reach_the_top_band() -> None:
    """Short interest is up to two weeks old. Without the fresh flow half, an
    extreme reading on the stale half must not present as an extreme state."""
    read = compute_equity_squeeze_read(
        _candles(), _snapshot(days_to_cover=30.0, change_pct=100.0), [], direction="short"
    )
    assert read.band != "extreme"
    assert any("flow" in note for note in read.notes)


@pytest.mark.unit
def test_rising_short_volume_is_scored_from_the_fresh_feed() -> None:
    ratios = [0.3] * 19 + [0.75]
    rising = [
        ShortVolumePoint(
            trade_date=date(2026, 7, 1) + timedelta(days=i),
            short_volume=int(1_000_000 * r),
            short_exempt_volume=0,
            total_volume=1_000_000,
        )
        for i, r in enumerate(ratios)
    ]
    read = compute_equity_squeeze_read(_candles(), _snapshot(), rising, direction="short")
    pressure = next(c for c in read.components if c.key == "short_volume_pressure")
    assert pressure.value > 0
    assert read.features["short_volume_ratio"] == pytest.approx(0.75)


@pytest.mark.unit
def test_cover_ladder_is_capped_by_the_position_and_labelled_in_adv_days() -> None:
    """Five days of average volume cannot buy back more stock than is short, and
    the bands are days — rendering them as price distances would relabel the axis."""
    ladder = model_cover_ladder(_snapshot(short_qty=5_000_000, avg_daily_volume=4_000_000), 20.0)
    assert ladder.unit == "adv_days"
    assert ladder.bands_pct == (1.0, 3.0, 5.0)
    # 1 day of ADV = 80M USD; the whole position is only 100M.
    assert ladder.notional_usd[0] == pytest.approx(80_000_000.0)
    assert ladder.notional_usd[2] == pytest.approx(100_000_000.0)
    # Unlike the crypto ladder this rests on published figures, not a modelled
    # leverage mix, and must not claim otherwise.
    assert ladder.assumption_based is False


@pytest.mark.unit
def test_missing_short_interest_narrows_the_read_without_crashing() -> None:
    read = compute_equity_squeeze_read(_candles(), None, _short_volume(), direction="short")
    assert "crowding: feed unavailable" in read.notes
    assert read.score >= 0.0


@pytest.mark.unit
def test_short_window_is_refused_rather_than_guessed() -> None:
    with pytest.raises(SqueezeComputationError):
        compute_equity_squeeze_read(_candles(count=MIN_CANDLES - 1), _snapshot(), _short_volume(), direction="short")


@pytest.mark.unit
def test_the_read_carries_the_tape_on_daily_bars_too() -> None:
    read = compute_equity_squeeze_read(_candles(), _snapshot(), _short_volume(), direction="short")
    assert read.tape.status in {"not_started", "starting", "underway", "fired", "faded"}
    assert read.features["tape_progress"] == read.tape.progress


@pytest.mark.unit
def test_short_interest_age_is_reported_so_staleness_is_visible() -> None:
    """Ten-day-old positioning presented beside a live price has to say so."""
    read = compute_equity_squeeze_read(
        _candles(),
        _snapshot(settlement_date=date(2026, 8, 1)),
        _short_volume(),
        direction="short",
        now=datetime(2026, 8, 17, tzinfo=UTC),
    )
    assert read.features["short_interest_age_days"] == 16.0


@pytest.mark.unit
def test_the_tape_looks_back_a_week_not_five_weeks() -> None:
    """The crypto anchor is 24 HOURLY bars. Reused on a daily grid it measures a
    five-week excursion against a one-session threshold — in the first live scan
    every single symbol read "already fired", which is a column saying nothing."""
    read = compute_equity_squeeze_read(_candles(), _snapshot(), _short_volume(), direction="short")
    assert read.tape.anchor_bars == 5
