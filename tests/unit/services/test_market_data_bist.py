"""B0 — Borsa İstanbul ingest.

The lane exists because the fund lane cannot say what a fund holds. Its data
comes from two free sources chosen by measurement, and both have a trap the
parsers here exist to contain.

**A quote is not a session.** İş Yatırım's ``dayClose`` is the last traded price
during the session and yesterday's close before the open. Written against
today's date it records an intraday tick as official, or copies yesterday's
number forward. So closes come from the history endpoint and the quote only
enriches the session its own timestamp names.

**A zero is not a price.** The source reports 0 for last/high/low before the
open. The fund lane already shipped a holding valued at a total loss to exactly
this, one migration ago.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from market_data_svc.bist import client as bist

pytestmark = pytest.mark.unit


# --- The universe ------------------------------------------------------------

_KAP = (
    r"{\"kapMemberTitle\":\"ACISELSAN ACIPAYAM SELÜLOZ SANAYİ VE TİCARET A.Ş.\","
    r"\"stockCode\":\"ACSEL\",\"cityName\":\"DENİZLİ\",\"kapMemberType\":\"IGS\"},"
    r"{\"kapMemberTitle\":\"ADEL KALEMCİLİK TİCARET VE SANAYİ A.Ş.\","
    r"\"stockCode\":\"ADEL\",\"cityName\":\"KOCAELİ\",\"kapMemberType\":\"IGS\"}"
)


def test_the_company_list_binds_each_title_to_its_own_ticker() -> None:
    """Matched as a pair, not as two flat lists: the lists drift apart the
    moment one company carries two stock codes, and several do."""
    rows = bist.parse_companies(_KAP)
    by_code = {r.ticker: r for r in rows}
    assert set(by_code) == {"ACSEL", "ADEL"}
    assert by_code["ACSEL"].unvan is not None
    assert by_code["ACSEL"].unvan.startswith("ACISELSAN")
    assert by_code["ADEL"].sehir == "KOCAELİ"
    assert by_code["ACSEL"].uye_tipi == "IGS"


def test_a_company_with_two_stock_codes_yields_a_row_for_each() -> None:
    """They are separate tradeable lines and the price source treats them so."""
    payload = (
        r"{\"kapMemberTitle\":\"ÇOK KODLU A.Ş.\",\"stockCode\":\"AAA, BBB\","
        r"\"cityName\":\"İSTANBUL\",\"kapMemberType\":\"IGS\"}"
    )
    rows = bist.parse_companies(payload)
    assert {r.ticker for r in rows} == {"AAA", "BBB"}
    assert all(r.unvan == "ÇOK KODLU A.Ş." for r in rows)


# --- The quote ---------------------------------------------------------------


def _quote(**over: object) -> list[dict[str, object]]:
    row: dict[str, object] = {
        "updateDate": "2026-09-03T09:21:50.661+03",
        "dayClose": 291.5,
        "open": 299.5,
        "high": 0,
        "low": 0,
        "volume": 0,
        "quantity": 0,
        "equity": 1018517000000,
        "circulationShare": 694761613.27,
    }
    row.update(over)
    return [row]


def test_a_pre_open_zero_is_not_read_as_a_high_or_a_low() -> None:
    """The source reports 0 before the first trade. Stored as a price it makes
    a share look like it traded at nothing."""
    q = bist.parse_quote("THYAO", _quote())
    assert q is not None
    assert q.yuksek is None
    assert q.dusuk is None
    # A zero VOLUME is a real fact about a session, so it survives.
    assert q.hacim == 0.0


def test_a_quote_carries_the_source_timestamp_not_an_assumed_date() -> None:
    """It is the only thing that says which session the snapshot describes."""
    q = bist.parse_quote("THYAO", _quote())
    assert q is not None
    assert q.guncelleme is not None
    assert q.guncelleme.date() == date(2026, 9, 3)


def test_a_ticker_the_source_refuses_is_not_a_share() -> None:
    """KAP lists member codes that never trade; the source rejects them by name
    (`EINVAL`). Letting it decide beats guessing from the ticker's shape."""
    refused = {"error": {"code": "EINVAL", "message": "Symbols ACP are not found"}}
    assert bist.parse_quote("ACP", refused) is None
    assert bist.parse_quote("ACP", []) is None


def test_a_quote_with_no_price_at_all_is_dropped() -> None:
    assert bist.parse_quote("XXXX", _quote(dayClose=0, last=0)) is None


def test_market_cap_comes_from_the_field_the_source_calls_equity() -> None:
    """`equity` is the market capitalisation, not shareholders' equity. Worth
    naming, because the field name says otherwise."""
    q = bist.parse_quote("THYAO", _quote())
    assert q is not None
    assert q.piyasa_degeri == 1018517000000.0


# --- The history -------------------------------------------------------------


def test_history_turns_epoch_millis_into_session_dates() -> None:
    payload = {"data": [[1756846800000, 329.25], [1756933200000, 322.5]]}
    rows = bist.parse_history("THYAO", payload)
    assert len(rows) == 2
    assert all(isinstance(d, date) and c > 0 for d, c in rows)


def test_history_drops_a_zero_close_rather_than_storing_it() -> None:
    payload = {"data": [[1756846800000, 0], [1756933200000, 322.5]]}
    assert [c for _, c in bist.parse_history("THYAO", payload)] == [322.5]


def test_an_unknown_endpoint_reads_as_empty_history_not_as_an_error() -> None:
    """ChartData.aspx answers 200 with an empty body for a method it does not
    have, so a typo looks exactly like a share with no history. The parser
    cannot tell them apart — which is why endpoint names are never built
    dynamically."""
    assert bist.parse_history("THYAO", None) == []
    assert bist.parse_history("THYAO", {}) == []


def test_the_referer_is_the_whole_authentication() -> None:
    """Every endpoint answers 401 without it and answers fully with it. There is
    no key, no cookie and no session."""
    headers = bist.BistClient()._headers("THYAO")
    assert "hisse=THYAO" in headers["Referer"]
    assert headers["X-Requested-With"] == "XMLHttpRequest"
    assert not any("authorization" in k.lower() for k in headers)


# --- The timezone, and the session still in progress -------------------------


def test_a_daily_point_is_stamped_at_istanbul_midnight_not_utc() -> None:
    """Read as UTC, local midnight lands on the PREVIOUS day and every session
    in the table is labelled one day early. The first 495k rows written here
    were, and the error was invisible until a close was compared to a quote."""
    # 1756846800000 is 2025-09-03 00:00 +03:00 — and 2025-09-02 21:00 UTC.
    rows = bist.parse_history("THYAO", {"data": [[1756846800000, 329.25]]})
    assert rows == [(date(2025, 9, 3), 329.25)]


def test_the_session_in_progress_is_not_stored_as_a_close() -> None:
    """While the market trades, the history endpoint's last point is a live
    price wearing today's date. Stored as a close it puts an intraday tick in
    the table as the day's official number."""
    closes = [(date(2026, 9, 2), 213.0), (date(2026, 9, 3), 216.0)]
    midday = datetime(2026, 9, 3, 12, 0, tzinfo=bist.ISTANBUL)
    assert bist.settled_sessions(closes, now=midday) == [(date(2026, 9, 2), 213.0)]


def test_todays_session_is_kept_once_it_has_settled() -> None:
    """After the close the point is the real thing, and dropping it would leave
    the table a day behind for no reason."""
    closes = [(date(2026, 9, 2), 213.0), (date(2026, 9, 3), 216.0)]
    evening = datetime(2026, 9, 3, 18, 45, tzinfo=bist.ISTANBUL)
    assert len(bist.settled_sessions(closes, now=evening)) == 2


def test_settlement_is_judged_in_istanbul_time_not_the_servers() -> None:
    """18:45 UTC is 21:45 in Istanbul — the same instant, and the session has
    long closed. Judging it in the server's zone would swing the cutoff by
    three hours and store a live tick on any host set to UTC."""
    closes = [(date(2026, 9, 3), 216.0)]
    utc_evening = datetime(2026, 9, 3, 18, 45, tzinfo=UTC)
    assert bist.settled_sessions(closes, now=utc_evening) == closes


# --- Hourly bars -------------------------------------------------------------


def test_hourly_points_decode_to_session_hours_in_istanbul_time() -> None:
    """1787814000000 is 2026-08-27 10:00 +03:00 — the session open, not 07:00."""
    rows = bist.parse_hourly("THYAO", {"data": [[1787814000000, 308.0]]})
    assert len(rows) == 1
    stamp, close = rows[0]
    assert stamp.astimezone(bist.ISTANBUL).hour == 10
    assert close == 308.0


def test_the_hour_in_progress_is_not_stored_as_a_closed_bar() -> None:
    """The newest hourly point during a session is the hour being traded right
    now; its close is a live price, and storing it means revising it next pass."""
    bars = [
        (datetime(2026, 9, 3, 12, 0, tzinfo=bist.ISTANBUL), 300.0),
        (datetime(2026, 9, 3, 13, 0, tzinfo=bist.ISTANBUL), 301.0),
    ]
    now = datetime(2026, 9, 3, 13, 40, tzinfo=bist.ISTANBUL)
    kept = bist.settled_hours(bars, now=now)
    assert [t.hour for t, _ in kept] == [12]


def test_an_hour_that_has_closed_is_kept() -> None:
    bars = [(datetime(2026, 9, 3, 12, 0, tzinfo=bist.ISTANBUL), 300.0)]
    now = datetime(2026, 9, 3, 13, 5, tzinfo=bist.ISTANBUL)
    assert bist.settled_hours(bars, now=now) == bars


def test_hourly_settlement_is_judged_in_istanbul_time() -> None:
    """10:30 UTC is 13:30 in Istanbul, so the 12:00 bar has closed. Judging it
    in the server's zone would keep a live bar on any host set to UTC."""
    bars = [(datetime(2026, 9, 3, 12, 0, tzinfo=bist.ISTANBUL), 300.0)]
    assert bist.settled_hours(bars, now=datetime(2026, 9, 3, 10, 30, tzinfo=UTC)) == bars
