"""Reading company facts from SEC XBRL.

Keyless: the only requirement is a ``User-Agent`` that identifies the caller
with a contact address, which SEC's fair-access policy asks for and enforces by
blocking anonymous-looking clients. Rate is capped at 10 requests a second for
everyone; this module paces well under that.

Three shapes of the same data exist and each is right for a different job:

* ``companyfacts/CIK##########.json`` — one company, every tag, every period,
  **with a ``filed`` date on every fact**. This is the point-in-time source and
  the only one a backtest may use.
* ``companyfacts.zip`` — the same thing for every filer, 1.4 GB, one download.
  Reading 3,800 members out of it beats 3,800 requests totalling ~11 GB.
* ``frames/<taxonomy>/<tag>/<unit>/CY2025Q4I.json`` — one tag, one period, every
  company, in a single 700 KB response. Excellent for a live cross-section and
  **unusable for a backtest**: it carries ``accn`` but no ``filed``, so there is
  no way to know whether a value was public on the day being simulated.

The fact stream is filtered on the way in rather than stored wholesale — see
:mod:`market_data_svc.us_fundamentals.concepts` for what survives and why.

Two traps worth naming.

**A missing daily index answers 403, not 404.** Asking for today's index before
it is published looks exactly like being blocked, so the caller must treat both
as "not published yet" and must not escalate a 403 into a credential problem it
does not have.

**The bulk archive is not type-consistent with the live API.** ``cik`` comes
back as an integer from ``data.sec.gov`` and, in the archive, as an integer for
some filers, a bare string for others and a zero-padded string for others again
— newer registrants skew toward strings. A parser that type-checked it dropped
710 companies here, a quarter of the universe, and the failure looked exactly
like "SEC has no facts for these names".
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from market_data_svc.us_fundamentals.concepts import (
    DEFAULT_FIRST_YEAR,
    STORED_FORMS,
    STORED_TAGS,
)
from platform_observability import get_logger

logger = get_logger(__name__)

SEC_BASE = "https://www.sec.gov"
SEC_DATA_BASE = "https://data.sec.gov"
TICKER_MAP_URL = f"{SEC_BASE}/files/company_tickers.json"
COMPANY_FACTS_BULK_URL = f"{SEC_BASE}/Archives/edgar/daily-index/xbrl/companyfacts.zip"

#: SEC's fair-access policy asks for a declared identity with a contact address
#: and blocks clients that look anonymous. Not optional, and not a secret.
DEFAULT_USER_AGENT = "agentic-trading-platform"

#: SEC's published ceiling is 10 requests a second. Half of it leaves room for
#: anything else on this host and still walks a day's filings in seconds.
DEFAULT_PACE_S = 0.2


class SecFault(RuntimeError):
    """A SEC request failed in a way the caller has to decide about."""


@dataclass(frozen=True)
class Fact:
    """One reported number, as one filing reported it."""

    cik: int
    taxonomy: str
    tag: str
    unit: str
    period_start: date | None
    period_end: date
    fy: int | None
    fp: str | None
    form: str | None
    filed: date
    accn: str
    val: float | None


#: How far a reported period may end after the filing that reports it. A
#: cover-page share count is legitimately dated a few days ahead ("shares
#: outstanding as of November 1" in a filing dated October 31); a debt maturity
#: schedule mis-tagged as a period end is years ahead. 130 facts in the archive
#: fall in the second group and would otherwise read as the newest known figures.
_MAX_FORWARD_DATING_DAYS = 90


def _as_cik(value: Any) -> int | None:
    """Accept every shape SEC uses: 320193, "2115436", "0001973239"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip().lstrip("0") or "0")
        except ValueError:
            return None
    return None


def _as_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


#: Filers do report nonsense here: one 10-K in the bulk archive carries
#: ``fy: 43646``, an Excel serial date that leaked through a filing agent. The
#: label is cosmetic — ``period_start`` and ``period_end`` are what identify a
#: period — so an implausible one becomes NULL rather than being stored or
#: widening the column to hold garbage.
_FY_RANGE = (1990, 2100)


def _as_fiscal_year(value: Any) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return value if _FY_RANGE[0] <= value <= _FY_RANGE[1] else None


def parse_ticker_map(payload: Any) -> dict[str, int]:
    """``{"0": {"cik_str": 320193, "ticker": "AAPL", ...}, ...}`` -> symbol->CIK.

    Later rows win on a duplicate ticker. SEC lists a handful of tickers twice
    where a company has multiple share classes registered under one CIK, and the
    CIK is the same in both, so the collision is harmless.
    """
    if not isinstance(payload, dict):
        return {}
    out: dict[str, int] = {}
    for row in payload.values():
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("ticker") or "").strip().upper()
        cik = row.get("cik_str")
        if not symbol or not isinstance(cik, int):
            continue
        out[symbol] = cik
    return out


def parse_company_facts(
    payload: Any,
    *,
    cik: int | None = None,
    tags: frozenset[str] = STORED_TAGS,
    forms: frozenset[str] = STORED_FORMS,
    first_year: int = DEFAULT_FIRST_YEAR,
) -> list[Fact]:
    """Flatten one company's facts, keeping only what a value screen reads.

    Every reported instance survives, including the several that describe the
    same period: a figure filed in the Q2 report and revised in the Q3 report are
    two facts here, distinguished by ``accn`` and ``filed``. Collapsing them
    would destroy the only evidence of what was public when.

    A fact with no ``filed`` date is dropped rather than dated by guess — such a
    row could not be used point-in-time, and keeping it would let a caller that
    forgot to filter read a value from the future. So is a fact whose period ends
    long after the filing that reports it, which is a mis-tagged maturity
    schedule rather than a report of anything.

    ``cik`` may be supplied by a caller that already knows which company's file
    it opened — the archive's member name is authoritative where the payload
    field is not even type-stable.
    """
    if not isinstance(payload, dict):
        return []
    company = cik if cik is not None else _as_cik(payload.get("cik"))
    if company is None:
        return []
    facts = payload.get("facts")
    if not isinstance(facts, dict):
        return []

    out: list[Fact] = []
    for taxonomy, tagged in facts.items():
        if not isinstance(tagged, dict):
            continue
        for tag, body in tagged.items():
            if tag not in tags or not isinstance(body, dict):
                continue
            units = body.get("units")
            if not isinstance(units, dict):
                continue
            for unit, entries in units.items():
                for entry in entries or []:
                    if not isinstance(entry, dict):
                        continue
                    form = entry.get("form")
                    if form not in forms:
                        continue
                    period_end = _as_date(entry.get("end"))
                    filed = _as_date(entry.get("filed"))
                    if period_end is None or filed is None or period_end.year < first_year:
                        continue
                    if (period_end - filed).days > _MAX_FORWARD_DATING_DAYS:
                        continue
                    accn = str(entry.get("accn") or "").strip()
                    if not accn:
                        continue
                    value = entry.get("val")
                    out.append(
                        Fact(
                            cik=company,
                            taxonomy=str(taxonomy),
                            tag=str(tag),
                            unit=str(unit),
                            period_start=_as_date(entry.get("start")),
                            period_end=period_end,
                            fy=_as_fiscal_year(entry.get("fy")),
                            fp=str(entry.get("fp"))[:4] if entry.get("fp") else None,
                            form=str(form)[:16],
                            filed=filed,
                            accn=accn[:24],
                            val=float(value) if isinstance(value, int | float) else None,
                        )
                    )
    return out


def parse_daily_index(text: str, *, forms: frozenset[str] = STORED_FORMS) -> list[int]:
    """CIKs that filed a report we care about, from a daily form index.

    The index is fixed-width-ish text with a header block; rows are split on
    runs of whitespace from the right, because a company name contains spaces
    and the trailing three fields never do.
    """
    out: list[int] = []
    seen: set[int] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("-", "Form Type", "Description:", "Last Data", "Comments:")):
            continue
        parts = stripped.rsplit(None, 3)
        if len(parts) != 4:
            continue
        head, cik_text, _date_text, _path = parts
        form = head.split(None, 1)[0] if head else ""
        if form not in forms:
            continue
        try:
            cik = int(cik_text)
        except ValueError:
            continue
        if cik not in seen:
            seen.add(cik)
            out.append(cik)
    return out


class SecClient:
    """Paced, identified access to SEC's public XBRL endpoints."""

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout_s: float = 60.0,
        pace_s: float = DEFAULT_PACE_S,
        max_attempts: int = 3,
    ) -> None:
        self._headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        self._timeout_s = timeout_s
        self._pace_s = pace_s
        self._max_attempts = max_attempts

    async def _get(self, url: str) -> httpx.Response | None:
        """``None`` for a 403/404, which both mean "not published"."""
        last: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            await asyncio.sleep(self._pace_s)
            try:
                async with httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=True) as client:
                    response = await client.get(url, headers=self._headers)
            except httpx.HTTPError as exc:
                last = exc
            else:
                if response.status_code in (403, 404):
                    # A daily index that does not exist yet answers 403, not 404.
                    # Neither is a credential problem: there are no credentials.
                    return None
                if response.status_code >= 400:
                    last = SecFault(f"HTTP {response.status_code} for {url}")
                else:
                    return response
            logger.warning("sec_request_retry", url=url, attempt=attempt, error=str(last))
            await asyncio.sleep(self._pace_s * attempt)
        raise SecFault(f"{url}: failed after {self._max_attempts} attempts: {last}")

    async def fetch_ticker_map(self) -> dict[str, int]:
        response = await self._get(TICKER_MAP_URL)
        if response is None:
            raise SecFault("company_tickers.json is unavailable")
        mapping = parse_ticker_map(response.json())
        logger.info("sec_ticker_map_fetched", symbols=len(mapping))
        return mapping

    async def fetch_company_facts(self, cik: int) -> list[Fact]:
        """One company's facts. ``[]`` when SEC has none — a real answer for a
        filer that has never submitted XBRL, not an error."""
        url = f"{SEC_DATA_BASE}/api/xbrl/companyfacts/CIK{cik:010d}.json"
        response = await self._get(url)
        if response is None:
            return []
        return parse_company_facts(response.json())

    async def fetch_filers_on(self, day: date) -> list[int] | None:
        """CIKs that filed a report on ``day``.

        ``None`` means the index for that day is not published — a weekend, a
        holiday, or today before SEC's nightly build. That is different from an
        empty list, which would mean a published day on which nobody filed.
        """
        quarter = (day.month - 1) // 3 + 1
        url = f"{SEC_BASE}/Archives/edgar/daily-index/{day.year}/QTR{quarter}/form.{day:%Y%m%d}.idx"
        response = await self._get(url)
        if response is None:
            return None
        return parse_daily_index(response.text)
