"""Unit tests for the Nasdaq screener transform.

The screener is a public endpoint this platform does not control, returning
~7200 rows of which most must not reach the scan. What these pin is that the
filtering happens on the way IN — a shell whose price series is mostly gaps
would otherwise dominate every relative-strength ranking by being noisy, and it
was never buyable in the first place.
"""

from __future__ import annotations

import pytest
from market_data_svc.equity_sectors.nasdaq import parse_universe
from market_data_svc.equity_sectors.sectors import sector_key_for_screener_label


def _payload(*rows: dict) -> dict:
    return {"data": {"rows": list(rows)}}


def _row(**overrides) -> dict:
    base = {
        "symbol": "NVDA",
        "name": "NVIDIA Corporation Common Stock",
        "lastsale": "$183.22",
        "marketCap": "5445242000000.00",
        "sector": "Technology",
        "industry": "Semiconductors",
        "country": "United States",
        "volume": "154382910",
        "ipoyear": "1999",
    }
    base.update(overrides)
    return base


@pytest.mark.unit
def test_parses_the_fields_the_scan_reads_including_the_currency_prefix() -> None:
    rows = parse_universe(_payload(_row()))
    assert len(rows) == 1
    row = rows[0]
    assert row.symbol == "NVDA"
    assert row.last_sale == pytest.approx(183.22)
    assert row.market_cap == pytest.approx(5.445242e12)
    assert row.sector_key == "technology"
    assert row.day_volume == 154382910


@pytest.mark.unit
def test_drops_names_below_the_floors() -> None:
    rows = parse_universe(
        _payload(
            _row(symbol="TINY", marketCap="12000000.00"),
            _row(symbol="PENNY", lastsale="$0.42"),
            _row(symbol="KEEP"),
        )
    )
    assert [r.symbol for r in rows] == ["KEEP"]


@pytest.mark.unit
def test_drops_instruments_that_are_not_common_stock() -> None:
    """Preferreds, warrants and units carry '/' or '^' and are a different
    instrument from the company the analysis is about."""
    rows = parse_universe(_payload(_row(symbol="BAC/PL"), _row(symbol="ABC^A"), _row(symbol="MSFT")))
    assert [r.symbol for r in rows] == ["MSFT"]


@pytest.mark.unit
def test_a_missing_market_cap_is_dropped_rather_than_treated_as_zero() -> None:
    assert parse_universe(_payload(_row(marketCap=""))) == []
    assert parse_universe(_payload(_row(marketCap="NA"))) == []


@pytest.mark.unit
def test_an_unmapped_sector_label_leaves_the_company_unassigned() -> None:
    """'Miscellaneous' and blanks are real in the feed. Bucketing them into
    whichever sector came first would put them in a population they are not in."""
    rows = parse_universe(_payload(_row(symbol="MISC", sector="Miscellaneous")))
    assert rows[0].sector_key is None
    assert rows[0].screener_sector == "Miscellaneous"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Finance", "financials"),
        ("Basic Materials", "materials"),
        ("Telecommunications", "communication"),
        ("Health Care", "health_care"),
        ("Miscellaneous", None),
        (None, None),
    ],
)
def test_the_screener_vocabulary_is_mapped_explicitly(label: str | None, expected: str | None) -> None:
    """The screener's labels are its own, not GICS: 'Finance' and 'Basic
    Materials' are the ones that silently mismap if the table is assumed."""
    assert sector_key_for_screener_label(label) == expected
