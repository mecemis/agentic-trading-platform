"""F0 — TEFAS fund ingest: parsing, the month-window rule, and the null trap.

The tests that matter here are the ones guarding facts about the feed that are
invisible in the code: that a window crossing a month boundary comes back empty
rather than erroring, that two TEFAS endpoints report the same return a
hundredfold apart, and that a missing period return is an absence.
"""

from __future__ import annotations

from datetime import UTC, date

import pytest
from market_data_svc.tefas_funds.client import (
    TefasFault,
    TefasThrottled,
    calendar_month_windows,
    parse_benchmarks,
    parse_daily,
    parse_returns,
    unwrap,
)

pytestmark = pytest.mark.unit


# --- The month-window rule -------------------------------------------------


def test_single_month_range_is_one_window() -> None:
    assert calendar_month_windows(date(2026, 8, 1), date(2026, 8, 31)) == [(date(2026, 8, 1), date(2026, 8, 31))]


def test_range_is_split_at_every_month_boundary() -> None:
    """The feed answers a straddling window with an empty list, not an error.

    A thirty-one day window inside one month works; the same length across a
    boundary returns nothing. So the split has to happen before the request.
    """
    assert calendar_month_windows(date(2026, 7, 20), date(2026, 9, 3)) == [
        (date(2026, 7, 20), date(2026, 7, 31)),
        (date(2026, 8, 1), date(2026, 8, 31)),
        (date(2026, 9, 1), date(2026, 9, 3)),
    ]


def test_five_years_is_sixty_windows() -> None:
    assert len(calendar_month_windows(date(2021, 9, 1), date(2026, 8, 31))) == 60


def test_reversed_range_yields_nothing() -> None:
    assert calendar_month_windows(date(2026, 9, 5), date(2026, 9, 1)) == []


def test_february_in_a_leap_year_ends_on_the_29th() -> None:
    windows = calendar_month_windows(date(2024, 2, 1), date(2024, 3, 2))
    assert windows[0] == (date(2024, 2, 1), date(2024, 2, 29))


# --- Envelopes -------------------------------------------------------------


def test_bare_list_envelope_is_accepted() -> None:
    """fonFiyatBilgiGetir answers with a list; the rest wrap in resultList."""
    assert unwrap([{"fonKodu": "AAV"}]) == [{"fonKodu": "AAV"}]


def test_result_list_envelope_is_unwrapped() -> None:
    assert unwrap({"errorCode": None, "resultList": [{"fonKodu": "AAV"}]}) == [{"fonKodu": "AAV"}]


def test_throttle_fault_raises_rather_than_reading_as_empty() -> None:
    """ERR-224 arrives as JSON. Treating it as no rows is how a backfill
    writes nothing and reports success."""
    with pytest.raises(TefasThrottled):
        unwrap(
            {
                "faultCode": "ERR-224",
                "faultString": "Because of reaching Throttling limit, message is BLOCKED!",
                "faultStatusCode": "429",
            }
        )


def test_unknown_fault_raises() -> None:
    with pytest.raises(TefasFault):
        unwrap({"fault": {"faultCode": "ERR-006", "faultString": "Method not found or disabled!"}})


# --- Daily rows ------------------------------------------------------------


_DAILY_PAYLOAD = {
    "errorCode": None,
    "resultList": [
        {
            "fonKodu": "AAV",
            "fonUnvan": "ATA PORTFÖY İKİNCİ HİSSE SENEDİ (TL) FONU",
            "tarih": "2026-08-28",
            "fiyat": 63.482708,
            "tedPaySayisi": 1937197,
            "kisiSayisi": 1976,
            "portfoyBuyukluk": 122978510.95,
            "borsaBultenFiyat": None,
            "rn": 1,
        },
        {"fonKodu": "", "tarih": "2026-08-28", "fiyat": 1.0},
        {"fonKodu": "ZZZ", "tarih": None, "fiyat": 1.0},
    ],
}


def test_daily_rows_carry_the_flow_fields() -> None:
    """Share count is why this table is not just a price series."""
    rows = parse_daily(_DAILY_PAYLOAD)
    assert len(rows) == 1
    row = rows[0]
    assert row.fon_kodu == "AAV"
    assert row.tarih == date(2026, 8, 28)
    assert row.pay_adedi == 1937197
    assert row.yatirimci_sayisi == 1976
    assert row.portfoy_buyukluk == pytest.approx(122978510.95)


def test_rows_without_a_code_or_a_date_are_dropped() -> None:
    assert len(parse_daily(_DAILY_PAYLOAD)) == 1


# --- Period returns --------------------------------------------------------


_RETURNS_PAYLOAD = {
    "errorCode": None,
    "resultList": [
        {
            "fonKodu": "AAV",
            "fonUnvan": "ATA PORTFÖY İKİNCİ HİSSE SENEDİ (TL) FONU",
            "fonTurAciklama": "Hisse Senedi Şemsiye Fonu",
            "tefasDurum": True,
            "getiri1a": 8.3681,
            "getiri3a": 6.8244,
            "getiri6a": 2.9584,
            "getiri1y": 24.0687,
            "getiriyb": 22.9159,
            "getiri3y": 100.4649,
            "getiri5y": 1261.6731,
            "riskDegeri": "6",
        },
        {
            "fonKodu": "NEW",
            "fonUnvan": "YENİ FON",
            "fonTurAciklama": "Değişken Şemsiye Fonu",
            "tefasDurum": True,
            "getiri1a": 3.1,
            "getiri1y": None,
            "getiri5y": None,
            "riskDegeri": None,
        },
    ],
}


def test_risk_value_arrives_as_a_string_and_becomes_a_number() -> None:
    rows = {r.fon_kodu: r for r in parse_returns(_RETURNS_PAYLOAD)}
    assert rows["AAV"].risk_degeri == 6


def test_a_fund_too_young_for_a_period_keeps_a_null_not_a_zero() -> None:
    """149 of 1058 funds have no one-year figure and 697 no five-year one.

    Reading those as 0.0 would rank a six-week-old fund above one that has
    compounded for four years — the same defect that put a -100% open-interest
    reading on the squeeze radar.
    """
    rows = {r.fon_kodu: r for r in parse_returns(_RETURNS_PAYLOAD)}
    assert rows["NEW"].getiri_1y is None
    assert rows["NEW"].getiri_5y is None
    assert rows["NEW"].getiri_1a == pytest.approx(3.1)
    assert rows["NEW"].risk_degeri is None


def test_returns_are_read_as_percentages() -> None:
    rows = {r.fon_kodu: r for r in parse_returns(_RETURNS_PAYLOAD)}
    assert rows["AAV"].getiri_1y == pytest.approx(24.0687)


# --- Benchmarks ------------------------------------------------------------


_PROFILE_PAYLOAD = {
    "errorCode": None,
    "resultList": [
        # The fund's own row and its category average share this payload with
        # the yardsticks and are not benchmarks.
        {"fonKodu": "AAV", "fonUnvan": "ATA PORTFÖY", "fonTuru": "Hisse", "fonTurGetiri": 0.240687},
        {"fonKodu": "HISSE SENEDI ŞEMSIYE FONU", "fonTuru": "Hisse", "fonTurGetiri": 0.3455},
        {"fonKodu": "BIST100", "fonUnvan": "BIST100", "fonTuru": "BIST100", "fonTurGetiri": 0.298016},
        {"fonKodu": "TUFE", "fonUnvan": "TUFE", "fonTuru": "TUFE", "fonTurGetiri": 0.317566},
        {"fonKodu": "MEVDUAT FAIZI", "fonUnvan": "MEVDUAT", "fonTuru": "MF", "fonTurGetiri": 0.4001},
    ],
}


def test_profile_fractions_are_converted_to_percent() -> None:
    """The same number this endpoint reports as 0.240687, the returns endpoint
    reports as 24.0687. Storing both raw would put a hundredfold error one
    join away."""
    rows = {r.benchmark_kod: r.getiri for r in parse_benchmarks(_PROFILE_PAYLOAD)}
    assert rows["BIST100"] == pytest.approx(29.8016)
    assert rows["TUFE"] == pytest.approx(31.7566)


def test_the_fund_and_its_category_are_not_stored_as_benchmarks() -> None:
    codes = {r.benchmark_kod for r in parse_benchmarks(_PROFILE_PAYLOAD)}
    assert codes == {"BIST100", "TUFE", "MEVDUAT FAIZI"}
    assert "AAV" not in codes


# --- Client and ingester guards --------------------------------------------


class _StubClient:
    """Records the windows asked for, without touching the network."""

    def __init__(self, rows_per_month: dict[date, int] | None = None) -> None:
        self.asked: list[tuple[date, date]] = []
        self._rows_per_month = rows_per_month or {}

    async def fetch_month(self, first: date, last: date) -> list[object]:
        from market_data_svc.tefas_funds.client import FundDailyRow

        self.asked.append((first, last))
        count = self._rows_per_month.get(first, 1)
        return [
            FundDailyRow(
                fon_kodu="AAV",
                fon_unvan="ATA",
                tarih=first,
                fiyat=1.0,
                pay_adedi=1.0,
                yatirimci_sayisi=1,
                portfoy_buyukluk=1.0,
            )
        ] * count


@pytest.mark.asyncio
async def test_client_refuses_a_window_that_crosses_a_month() -> None:
    """The API would answer this with an empty list. A caller could not tell
    that apart from a month in which nothing traded, so it is refused here."""
    from market_data_svc.tefas_funds.client import TefasClient

    client = TefasClient()
    with pytest.raises(ValueError, match="crosses a month boundary"):
        await client.fetch_month(date(2026, 7, 20), date(2026, 8, 19))


@pytest.mark.asyncio
async def test_backfill_skips_months_already_settled(monkeypatch: pytest.MonkeyPatch) -> None:
    """A settled month costs 27 seconds and 10 MB and cannot change.

    Completeness is judged on stored session count, not on the calendar: a month
    fetched during an outage is short, and a date comparison would call it done.
    """
    from market_data_svc.tefas_funds import ingester as ingester_module

    stored = {
        date(2026, 6, 1): 21,  # settled — skip
        date(2026, 7, 1): 4,  # partial — re-read
    }

    async def _stored_months(_session: object) -> dict[date, int]:
        return stored

    class _NullSession:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_: object) -> bool:
            return False

    monkeypatch.setattr(ingester_module.repository, "stored_months", _stored_months)
    monkeypatch.setattr(ingester_module, "get_session", lambda: _NullSession())

    async def _upsert_daily(_session: object, rows: list[object], *, now: object) -> int:
        return len(rows)

    monkeypatch.setattr(ingester_module.repository, "upsert_daily", _upsert_daily)

    client = _StubClient()
    ing = ingester_module.TefasFundIngester(client=client, backfill_years=1, month_pace_s=0.0)

    class _FixedClock:
        def now(self) -> object:
            from datetime import datetime

            return datetime(2026, 8, 31, 12, 0, tzinfo=UTC)

    monkeypatch.setattr(ingester_module, "get_clock", lambda: _FixedClock())

    await ing.backfill()

    asked_months = [first for first, _ in client.asked]
    assert date(2026, 6, 1) not in asked_months, "a settled month was re-read"
    assert date(2026, 7, 1) in asked_months, "a partial month was not re-read"
    assert date(2026, 8, 1) not in asked_months, "the current month is the daily step's job"
