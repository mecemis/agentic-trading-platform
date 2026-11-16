"""The risk-free leg of the equity risk premium, for both markets.

An earnings yield on its own says nothing about whether stocks are cheap. A 6%
yield is generous against a 2% deposit rate and poor against a 45% one, and
Türkiye supplies both cases within a few years of each other. So the premium —
what equities pay ABOVE the alternative — is the number that travels, and it
needs a credible alternative for each market.

**US: the Treasury's own daily par yield curve.** Keyless CSV, published by the
issuer of the instrument, no vendor in between. The ten-year point is the
conventional discount rate for equities.

**Türkiye: the deposit rate the fund lane already stores.** TEFAS publishes the
same benchmark set it scores funds against — deposit rate, inflation, BIST100 —
and the deposit rate is what a Turkish saver actually gives up to hold shares. A
government bond yield would be more conventional and would need another source
and another key; the deposit rate is the real alternative for this operator and
it is already in the database.

**Inflation is fetched alongside, and only for Türkiye.** A 30% nominal return
against 35% inflation is a loss, and no amount of nominal arithmetic reveals
that. The real rate is stored so every lira figure on the regime row can be read
in terms that survive a year.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

#: Treasury's daily par yield curve, one file per year, no key required.
TREASURY_CSV_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all"
    "?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv"
)

#: The conventional equity discount rate.
TREASURY_TENOR = "10 Yr"

#: TEFAS's own benchmark codes, already stored by the fund lane.
DEPOSIT_BENCHMARK = "MEVDUAT FAIZI"
INFLATION_BENCHMARK = "TUFE"

#: Benchmark returns are stored per horizon in months; twelve is the annual rate.
ANNUAL_PERIOD = 12


@dataclass(frozen=True)
class RiskFree:
    """An annual rate and where it came from, as a fraction rather than percent."""

    rate: float
    source: str
    as_of: date | None


def parse_treasury_csv(text: str, *, tenor: str = TREASURY_TENOR) -> tuple[date, float] | None:
    """The newest row's yield, as a fraction.

    The file is newest-first, but that is not relied upon: the maximum date wins,
    because a file that changes order would otherwise silently pin the rate to
    whatever January printed.
    """
    reader = csv.DictReader(io.StringIO(text))
    best: tuple[date, float] | None = None
    for row in reader:
        raw_date = (row.get("Date") or "").strip()
        raw_value = (row.get(tenor) or "").strip()
        if not raw_date or not raw_value:
            continue
        try:
            # Treasury writes MM/DD/YYYY.
            month, day, year = (int(part) for part in raw_date.split("/"))
            observed = date(year, month, day)
            # Published as a percentage; stored everywhere here as a fraction.
            value = float(raw_value) / 100.0
        except (ValueError, TypeError):
            continue
        if best is None or observed > best[0]:
            best = (observed, value)
    return best


async def fetch_us_risk_free(*, year: int, timeout_s: float = 30.0) -> RiskFree | None:
    """The latest ten-year Treasury yield."""
    url = TREASURY_CSV_URL.format(year=year)
    try:
        async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True) as client:
            response = await client.get(url, headers={"User-Agent": "cryptoplatform-research"})
    except httpx.HTTPError as exc:
        logger.warning("treasury_fetch_failed", error=str(exc))
        return None
    if response.status_code >= 400:
        logger.warning("treasury_http_error", status=response.status_code)
        return None
    parsed = parse_treasury_csv(response.text)
    if parsed is None:
        return None
    observed, rate = parsed
    return RiskFree(rate=rate, source=f"US Treasury {TREASURY_TENOR} par yield", as_of=observed)


def benchmark_rate(rows: list[dict[str, Any]], *, code: str) -> tuple[float, date] | None:
    """The newest annual return for one TEFAS benchmark, as a fraction.

    Returns are stored as percentages. Converting here rather than at the call
    site keeps one convention — fractions — everywhere downstream, which is what
    lets an earnings yield and a deposit rate be subtracted at all.
    """
    candidates = [
        row
        for row in rows
        if row.get("benchmark_kod") == code
        and int(row.get("periyod") or 0) == ANNUAL_PERIOD
        and row.get("getiri") is not None
        and isinstance(row.get("as_of"), date)
    ]
    if not candidates:
        return None
    newest = max(candidates, key=lambda row: row["as_of"])
    return float(newest["getiri"]) / 100.0, newest["as_of"]


def real_rate(nominal: float | None, inflation: float | None) -> float | None:
    """Fisher, not subtraction.

    At Turkish inflation the difference matters: 45% nominal against 35%
    inflation is 7.4% real, not 10%. Subtracting overstates the reward for
    holding cash by a third, which is exactly the comparison this row exists to
    get right.
    """
    if nominal is None or inflation is None or inflation <= -1.0:
        return None
    return (1.0 + nominal) / (1.0 + inflation) - 1.0
