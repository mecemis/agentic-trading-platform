"""B1b — publishing BIST sessions as candles.

The chart, its indicators, the levels engine and the watchlist all read
market_data.candles, so BIST is projected into that table rather than given a
reader of its own.

What these tests pin down is the honesty of that projection. The source
publishes close-only history and a candle row cannot hold a null, so a
back-filled session must be written flat — and a flat bar is only safe as long
as nothing downstream mistakes its zero range for a measured one.
"""

from __future__ import annotations

from datetime import UTC, date
from decimal import Decimal

import pytest
from market_data_svc.bist import projector

pytestmark = pytest.mark.unit


def _row(**over: object) -> dict[str, object]:
    row: dict[str, object] = {
        "ticker": "ASELS",
        "tarih": date(2026, 9, 2),
        "kapanis": 380.75,
        "acilis": None,
        "yuksek": None,
        "dusuk": None,
        "hacim": None,
        "islem_adedi": None,
    }
    row.update(over)
    return row


def test_a_close_only_session_becomes_a_flat_bar_not_an_invented_range() -> None:
    """The alternative would be indistinguishable from a real range
    downstream, which is the one thing a chart must not do."""
    bar = projector.to_candle(_row())
    assert bar["open"] == bar["high"] == bar["low"] == bar["close"] == Decimal("380.75")
    assert bar["volume"] == Decimal(0)


def test_an_enriched_session_keeps_the_real_open_high_low_and_volume() -> None:
    bar = projector.to_candle(_row(acilis=383.5, yuksek=385.0, dusuk=379.0, hacim=81_748_010.5, islem_adedi=213_163))
    assert bar["open"] == Decimal("383.5")
    assert bar["high"] == Decimal("385.0")
    assert bar["low"] == Decimal("379.0")
    # Shares in `volume`, the lira they cost in `quote_volume`.
    assert bar["volume"] == Decimal("213163")
    assert bar["quote_volume"] == Decimal("81748010.5")


def test_the_bar_is_stamped_at_the_session_open_not_local_midnight() -> None:
    """Local midnight works for the US lane because New York is BEHIND UTC.
    Istanbul is ahead, so its midnight is 21:00 UTC the previous day and every
    bar would sit a day early on a UTC axis — the meta endpoint reported a
    2026-09-02 session as 2026-09-01 before this. 10:00 +03:00 is 07:00 UTC:
    the same calendar day in both zones, and the truth about when it opened."""
    bar = projector.to_candle(_row())
    assert bar["open_time"].isoformat().startswith("2026-09-02T10:00:00+03:00")
    # The whole point: the same calendar day read in UTC.
    assert bar["open_time"].astimezone(UTC).date() == date(2026, 9, 2)
    assert bar["close_time"].isoformat().startswith("2026-09-02T18:10:00+03:00")


def test_a_bar_that_would_be_impossible_on_its_face_is_clamped() -> None:
    """If the source's enrichment disagrees with its own history, the table
    should still never hold a high below the close."""
    bar = projector.to_candle(_row(kapanis=400.0, yuksek=390.0, dusuk=395.0, acilis=392.0))
    assert bar["high"] >= bar["close"] >= 0
    assert bar["low"] <= bar["close"]


def test_traded_value_goes_to_quote_volume_not_to_volume() -> None:
    """Lira is what was PAID, so it is a quote volume. Holding it in `volume`
    made that column mean shares at one interval and money at another."""
    bar = projector.to_candle(_row(hacim=81_748_010.5))
    assert bar["quote_volume"] == Decimal("81748010.5")
    assert bar["volume"] == Decimal(0)


def test_a_share_count_too_large_for_an_int_column_still_projects() -> None:
    """The bug this fixes, at the value that caused it.

    `islem_adedi` reads like a trade count and is a share QUANTITY: SASA traded
    11.1 billion shares on 2026-09-09. Written to the int32 `trade_count`
    column it raised `value out of int32 range`, and since the projection is a
    single executemany, that one number stopped EVERY BIST daily candle from
    being written — freezing the chart and pinning every BIST watchlist row at
    0.00% change.
    """
    bar = projector.to_candle(_row(hacim=31_405_924_872.0, islem_adedi=11_119_937_208.0))
    assert bar["volume"] == Decimal("11119937208")
    assert bar["quote_volume"] == Decimal("31405924872")
    # Nothing may land in the narrow column; the source publishes no count.
    assert bar["trade_count"] == 0


def test_no_trade_count_is_invented_from_a_quantity() -> None:
    """A number here would be read as a number of trades. There isn't one."""
    assert projector.to_candle(_row(islem_adedi=213_163))["trade_count"] == 0


def test_the_exchange_id_is_its_own_and_the_interval_is_daily_only() -> None:
    """The chart's exchange picker is the only place a reader learns which
    market they are looking at, and the table has no other interval to serve."""
    bar = projector.to_candle(_row())
    assert bar["exchange"] == "bist"
    assert bar["interval"] == "1d"


def _bars(day: int = 3):
    from datetime import datetime

    from market_data_svc.bist.client import ISTANBUL

    return [
        (datetime(2026, 9, day, h, 0, tzinfo=ISTANBUL), price) for h, price in ((10, 100.0), (11, 104.0), (12, 102.0))
    ]


def test_an_hourly_bar_opens_where_the_previous_hour_closed() -> None:
    """The source gives one price per hour. An open does not have to be
    fetched: on a continuously traded book, the price a bar opens at IS the
    price the previous bar closed at."""
    bars = projector.hourly_candles("ASELS", _bars())
    assert [float(b["open"]) for b in bars] == [100.0, 100.0, 104.0]
    assert [float(b["close"]) for b in bars] == [100.0, 104.0, 102.0]
    # Real bodies, so the chart draws candles rather than dashes.
    assert float(bars[1]["high"]) == 104.0 and float(bars[1]["low"]) == 100.0


def test_the_first_bar_of_a_session_opens_at_the_days_own_open() -> None:
    """Captured live by the daily enrichment. Carrying the previous session's
    last price across the overnight gap would invent a move that never traded."""
    from datetime import date

    bars = projector.hourly_candles("ASELS", _bars(), session_opens={date(2026, 9, 3): 98.5})
    assert float(bars[0]["open"]) == 98.5
    assert float(bars[0]["low"]) == 98.5


def test_high_and_low_stay_at_the_body_because_the_hour_range_is_unpublished() -> None:
    """The quote carries the DAY's extremes, so an hour that did not set a new
    daily high leaves its own high unknowable. Widening the bar to guess one
    would invent the exact number a reader would trust."""
    bars = projector.hourly_candles("ASELS", _bars())
    for bar in bars:
        assert float(bar["high"]) == max(float(bar["open"]), float(bar["close"]))
        assert float(bar["low"]) == min(float(bar["open"]), float(bar["close"]))


def test_an_hourly_bar_closes_before_the_next_hour_opens() -> None:
    from datetime import datetime

    from market_data_svc.bist.client import ISTANBUL

    bar = projector.hourly_candles("ASELS", _bars())[1]
    assert bar["interval"] == "1h"
    assert bar["close_time"].astimezone(ISTANBUL).hour == 11
    assert bar["close_time"] < datetime(2026, 9, 3, 12, 0, tzinfo=ISTANBUL)
