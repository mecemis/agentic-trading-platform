"""Unit tests for the FINRA parsers.

Both feeds are plain public files that this platform does not control, so what
these pin is tolerance: a footer line, a blank field or one malformed row must
cost that row and nothing else. Refusing a whole file over a single bad line
would mean a day with no short-side evidence at all — and the equity scan would
show "quiet" rather than "unavailable", which is a different claim.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.equity_short.finra import parse_reg_sho, parse_short_interest

_REG_SHO = """Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market
20260813|A|261283.883609|4800|445540.575669|B,Q,N
20260813|AA|1177789.480590|2016|2623720.718395|B,Q,N
20260813|BAD|notanumber|0|100|B
20260813|ZERO|100|0|0|B
Records: 4
"""


@pytest.mark.unit
def test_reg_sho_parses_fractional_volumes() -> None:
    """FINRA prints fractional shares. Parsing them as ints would drop the file."""
    rows = parse_reg_sho(_REG_SHO)
    first = next(r for r in rows if r.symbol == "A")
    assert first.trade_date == date(2026, 8, 13)
    assert first.short_volume == 261283
    assert first.total_volume == 445540


@pytest.mark.unit
def test_reg_sho_skips_the_footer_and_bad_rows_without_losing_the_file() -> None:
    symbols = {r.symbol for r in parse_reg_sho(_REG_SHO)}
    assert symbols == {"A", "AA"}  # BAD unparseable, ZERO has no volume to divide by


@pytest.mark.unit
def test_reg_sho_drops_zero_volume_rather_than_dividing_by_it() -> None:
    # The ratio is short/total; a zero-volume session would be a div-by-zero or,
    # worse, a silent 0% "no short selling" reading.
    assert all(r.total_volume > 0 for r in parse_reg_sho(_REG_SHO))


@pytest.mark.unit
def test_short_interest_maps_the_fields_the_scan_actually_reads() -> None:
    rows = parse_short_interest(
        [
            {
                "symbolCode": "GME",
                "settlementDate": "2026-07-31",
                "marketClassCode": "NYSE",
                "issueName": "GameStop Corp. Class A",
                "currentShortPositionQuantity": 53736062,
                "previousShortPositionQuantity": 55426276,
                "averageDailyVolumeQuantity": 3150012,
                "daysToCoverQuantity": 17.06,
                "changePercent": -3.05,
            }
        ]
    )
    assert len(rows) == 1
    row = rows[0]
    assert row.symbol == "GME"
    assert row.settlement_date == date(2026, 7, 31)
    assert row.days_to_cover == 17.06
    assert row.change_pct == -3.05


@pytest.mark.unit
def test_short_interest_drops_rows_with_no_position_rather_than_zeroing_them() -> None:
    """A missing position is not a position of zero — one is absent evidence and
    the other would rank as "nothing to cover", which is a finding."""
    rows = parse_short_interest(
        [
            {"symbolCode": "AAA", "settlementDate": "2026-07-31"},
            {"symbolCode": "", "settlementDate": "2026-07-31", "currentShortPositionQuantity": 5},
            {"symbolCode": "BBB", "settlementDate": "not-a-date", "currentShortPositionQuantity": 5},
        ]
    )
    assert rows == []


@pytest.mark.unit
def test_short_interest_tolerates_missing_optional_fields() -> None:
    rows = parse_short_interest(
        [
            {
                "symbolCode": "CCC",
                "settlementDate": "2026-07-31",
                "currentShortPositionQuantity": 1000,
                "daysToCoverQuantity": None,
                "averageDailyVolumeQuantity": "",
            }
        ]
    )
    assert rows[0].days_to_cover is None
    assert rows[0].avg_daily_volume is None


# --- absent files and cold-start ordering -----------------------------------


class _FakeResponse:
    def __init__(self, status_code: int, text: str = "") -> None:
        self.status_code = status_code
        self.text = text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise AssertionError(f"raise_for_status called for {self.status_code} — it should have been absorbed")


class _FakeClient:
    def __init__(self, response: _FakeResponse) -> None:
        self._response = response

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get(self, url: str) -> _FakeResponse:
        return self._response


@pytest.mark.unit
@pytest.mark.parametrize("status", [403, 404])
@pytest.mark.asyncio
async def test_an_unpublished_session_is_absent_not_an_error(monkeypatch, status: int) -> None:
    """FINRA's CDN is an S3 bucket without list permission: today's file, before
    it is published, answers 403 rather than 404. Treating that as a failure
    logged an error every cycle for a condition that resolves itself."""
    from market_data_svc.equity_short import finra

    monkeypatch.setattr(finra.httpx, "AsyncClient", lambda **_: _FakeClient(_FakeResponse(status)))
    assert await finra.FinraClient().fetch_short_volume(date(2026, 8, 17)) == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_real_server_error_still_raises(monkeypatch) -> None:
    """Absorbing 500 too would turn a FINRA outage into a silent empty day."""
    from market_data_svc.equity_short import finra

    class _Boom(_FakeResponse):
        def raise_for_status(self) -> None:
            raise RuntimeError("500")

    monkeypatch.setattr(finra.httpx, "AsyncClient", lambda **_: _FakeClient(_Boom(500)))
    with pytest.raises(RuntimeError):
        await finra.FinraClient().fetch_short_volume(date(2026, 8, 17))


@pytest.mark.unit
@pytest.mark.asyncio
async def test_dependent_workers_wait_for_the_universe_instead_of_skipping_an_hour() -> None:
    """Regression: the FINRA pull and its two consumers start together and the
    pull takes ~25s, so both consumers found an empty universe, skipped, and
    then did nothing for a full interval."""
    from market_data_svc.equity_short.universe import wait_for_universe

    calls = {"n": 0}

    async def source() -> list[str]:
        calls["n"] += 1
        return ["GME"] if calls["n"] >= 3 else []

    assert await wait_for_universe(source, worker="test", grace_s=5.0, poll_s=0.01) == ["GME"]
    assert calls["n"] == 3


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_universe_wait_is_bounded_so_an_outage_delays_rather_than_cancels() -> None:
    from market_data_svc.equity_short.universe import wait_for_universe

    async def empty() -> list[str]:
        return []

    assert await wait_for_universe(empty, worker="test", grace_s=0.03, poll_s=0.01) == []
