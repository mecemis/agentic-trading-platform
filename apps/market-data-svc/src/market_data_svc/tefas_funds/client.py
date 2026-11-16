"""TEFAS access. Fetching is separated from parsing so transforms stay testable.

Three properties of this API shape everything below, and each was verified
against the live service on 2026-08-31 rather than inferred:

**The date window must lie inside a single calendar month.** ``20260801``
→ ``20260831`` returns August. ``20260720`` → ``20260819`` — thirty-one days,
same length — returns ``[]``. Not an error, not a truncated page: an empty list
that is indistinguishable from "no funds traded". So the window split is
structural here (:func:`calendar_month_windows`) instead of a comment nobody
reads, and a caller cannot express a straddling range.

**One request carries a whole month of the whole universe.** August 2026 is
42,670 rows over 2044 funds and 21 sessions — 10 MB in 27 seconds. That makes
the five-year backfill sixty requests rather than the hundred thousand a
per-fund loop would need, so the ingester is built around the monthly call and
never around a per-fund one.

**It throttles.** Sustained calls earn ``ERR-224 / HTTP 429``. There is no
``Retry-After``, so recovery is a fixed backoff and requests are paced.

The old ``/api/DB/Bind*`` endpoints every TEFAS scraper on the internet uses are
dead — they answer ``ERR-006 Method not found or disabled``. The site moved to
``/api/funds/*``. Note also that the pages sit behind an F5 bot challenge while
these endpoints do not: plain HTTP is correct here, and adding a browser would
buy nothing but a dependency.
"""

from __future__ import annotations

import asyncio
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

BASE_URL = "https://www.tefas.gov.tr/api/funds"

#: The API answers a bare client but not an obviously scripted one, and the
#: referer is what the site's own front end sends.
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0 Safari/537.36",
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Referer": "https://www.tefas.gov.tr/tr/fon-verileri",
}

#: Well above the ~2050 funds a single session carries, so a month never
#: silently truncates. The API pages on row ordinals, not on funds.
_PAGE_ROWS = 60_000

#: Only investment funds. Pension (EMK) and exchange-traded (BYF) funds are a
#: different universe with different economics and are deliberately out of scope.
FUND_TYPE = "YAT"

#: History reaches about five years back; ``20200901`` returns nothing while
#: ``20210901`` returns 637 funds. The horizon rolls, so it is a floor to
#: respect rather than a constant to trust.
HISTORY_YEARS = 5


class TefasThrottled(RuntimeError):
    """The service refused the call with ERR-224. Retryable after a pause."""


class TefasFault(RuntimeError):
    """The service answered with a fault envelope that is not a throttle."""


@dataclass(frozen=True)
class FundDailyRow:
    """One fund on one session.

    ``pay_adedi`` is the point of this row beyond price. Its day-over-day change
    times price is money entering or leaving the fund, cleanly separated from
    what the price itself did — the one flow measure TEFAS gives away free.
    """

    fon_kodu: str
    fon_unvan: str | None
    tarih: date
    fiyat: float | None
    pay_adedi: float | None
    yatirimci_sayisi: int | None
    portfoy_buyukluk: float | None


@dataclass(frozen=True)
class FundReturnRow:
    """One fund's period returns, as percentages.

    Every field is nullable and stays that way. 149 of 1058 funds have no
    one-year figure and 697 have no five-year one, because they did not exist
    yet. Reading those as zero would rank a fund launched last month above one
    that has compounded for four years, which is the same defect that put a
    ``-100%`` open-interest reading on the squeeze radar.
    """

    fon_kodu: str
    fon_unvan: str | None
    kategori: str | None
    tefas_durum: bool
    risk_degeri: int | None
    getiri_1a: float | None
    getiri_3a: float | None
    getiri_6a: float | None
    getiri_1y: float | None
    getiri_ytd: float | None
    getiri_3y: float | None
    getiri_5y: float | None


@dataclass(frozen=True)
class BenchmarkRow:
    """What a comparison yardstick returned over the period, as a percentage.

    Verified identical across funds, so one call describes the market rather
    than one fund's view of it. The fund's own category average arrives on the
    same call and is *not* a benchmark — it is stored separately.
    """

    benchmark_kod: str
    getiri: float


def calendar_month_windows(start: date, end: date) -> list[tuple[date, date]]:
    """Split ``start``..``end`` into windows that never cross a month boundary.

    The API's silent empty answer for a straddling range makes this the only
    safe way to ask for a span, so every range request is routed through here.
    """
    if end < start:
        return []
    windows: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        last_of_month = date(cursor.year, cursor.month, monthrange(cursor.year, cursor.month)[1])
        windows.append((cursor, min(last_of_month, end)))
        cursor = last_of_month + timedelta(days=1)
    return windows


def _as_float(value: Any) -> float | None:
    """Absence stays absence. Only a real number becomes a number."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    parsed = _as_float(value)
    return None if parsed is None else int(parsed)


def _as_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def raise_for_fault(payload: Any) -> None:
    """Turn a fault envelope into an exception before anything reads it as data.

    Faults come back with an HTTP 200 as often as not, at the top level or
    nested under ``fault`` — both shapes were seen from the same gateway. This
    is separate from :func:`unwrap` because it is also the check the transport
    runs on every response, where materialising a 42,670-row list just to find
    out the call succeeded would be the expensive way to ask.
    """
    if not isinstance(payload, dict):
        return
    nested = payload.get("fault")
    fault: dict[str, Any] = nested if isinstance(nested, dict) else payload
    code = fault.get("faultCode")
    if not code:
        return
    message = str(fault.get("faultString") or code)
    if str(code) == "ERR-224" or str(fault.get("faultStatusCode")) == "429":
        raise TefasThrottled(message)
    raise TefasFault(f"{code}: {message}")


def unwrap(payload: Any) -> list[dict[str, Any]]:
    """Normalise the three envelopes this API uses into a list of rows.

    ``fonFiyatBilgiGetir`` answers with a bare list, the rest wrap rows in
    ``resultList``, and any of them can answer with a fault object carrying
    HTTP 200-shaped JSON. Treating a fault as an empty result is how a throttled
    backfill quietly writes nothing and reports success, so faults raise.
    """
    raise_for_fault(payload)
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    rows = payload.get("resultList")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def parse_daily(payload: Any) -> list[FundDailyRow]:
    out: list[FundDailyRow] = []
    for raw in unwrap(payload):
        code = str(raw.get("fonKodu") or "").strip().upper()
        tarih = _as_date(raw.get("tarih"))
        if not code or tarih is None:
            continue
        out.append(
            FundDailyRow(
                fon_kodu=code,
                fon_unvan=(str(raw.get("fonUnvan")).strip() or None) if raw.get("fonUnvan") else None,
                tarih=tarih,
                fiyat=_as_float(raw.get("fiyat")),
                pay_adedi=_as_float(raw.get("tedPaySayisi")),
                yatirimci_sayisi=_as_int(raw.get("kisiSayisi")),
                portfoy_buyukluk=_as_float(raw.get("portfoyBuyukluk")),
            )
        )
    return out


def parse_returns(payload: Any) -> list[FundReturnRow]:
    out: list[FundReturnRow] = []
    for raw in unwrap(payload):
        code = str(raw.get("fonKodu") or "").strip().upper()
        if not code:
            continue
        out.append(
            FundReturnRow(
                fon_kodu=code,
                fon_unvan=(str(raw.get("fonUnvan")).strip() or None) if raw.get("fonUnvan") else None,
                kategori=(str(raw.get("fonTurAciklama")).strip() or None) if raw.get("fonTurAciklama") else None,
                tefas_durum=bool(raw.get("tefasDurum")),
                # Arrives as a string ("6") for 939 funds and null for 119.
                risk_degeri=_as_int(raw.get("riskDegeri")),
                getiri_1a=_as_float(raw.get("getiri1a")),
                getiri_3a=_as_float(raw.get("getiri3a")),
                getiri_6a=_as_float(raw.get("getiri6a")),
                getiri_1y=_as_float(raw.get("getiri1y")),
                getiri_ytd=_as_float(raw.get("getiriyb")),
                getiri_3y=_as_float(raw.get("getiri3y")),
                getiri_5y=_as_float(raw.get("getiri5y")),
            )
        )
    return out


#: Yardsticks, as opposed to the fund's own row and its category average, which
#: arrive on the same call and mean different things.
BENCHMARK_CODES = frozenset({"BIST100", "BIST30", "ALTIN", "USD", "EUR", "MEVDUAT FAIZI", "TUFE"})


def parse_benchmarks(payload: Any) -> list[BenchmarkRow]:
    """Read the yardsticks, converting fractions to percent.

    This endpoint reports 0.240687 for the same period the returns endpoint
    reports as 24.0687 — a hundredfold difference between two TEFAS endpoints
    for one number, confirmed by recomputing it from the NAV series. Everything
    stored downstream is a percentage, so the conversion happens here, once.
    """
    out: list[BenchmarkRow] = []
    for raw in unwrap(payload):
        code = str(raw.get("fonKodu") or "").strip().upper()
        value = _as_float(raw.get("fonTurGetiri"))
        if code not in BENCHMARK_CODES or value is None:
            continue
        out.append(BenchmarkRow(benchmark_kod=code, getiri=value * 100.0))
    return out


class TefasClient:
    """Paced, retrying access to the TEFAS fund endpoints."""

    def __init__(
        self,
        *,
        timeout_s: float = 180.0,
        pace_s: float = 2.0,
        throttle_backoff_s: float = 60.0,
        max_attempts: int = 4,
    ) -> None:
        self._timeout_s = timeout_s
        #: Minimum gap between any two calls, enforced rather than advisory. The
        #: monthly call takes ~27s on its own and never needs it; the small ones
        #: do, because founder attribution fires sixty-two of them in a row and
        #: that is precisely what earns an ERR-224.
        self._pace_s = pace_s
        #: No Retry-After is sent; 60s was observed to clear ERR-224.
        self._throttle_backoff_s = throttle_backoff_s
        self._max_attempts = max_attempts
        self._gate = asyncio.Lock()
        self._last_call_at: float | None = None

    async def _pace(self) -> None:
        """Hold until ``pace_s`` has passed since the last request went out."""
        now = asyncio.get_running_loop().time()
        if self._last_call_at is not None and (now - self._last_call_at) < self._pace_s:
            await asyncio.sleep(self._pace_s - (now - self._last_call_at))

    async def _post(self, endpoint: str, body: dict[str, Any]) -> Any:
        url = f"{BASE_URL}/{endpoint}"
        last: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                # Serialised: two concurrent callers would each see an
                # untouched clock and both fire immediately, which is the
                # pacing bug rather than the pacing.
                async with self._gate:
                    await self._pace()
                    async with httpx.AsyncClient(timeout=self._timeout_s, headers=_HEADERS) as client:
                        response = await client.post(url, json=body)
                    self._last_call_at = asyncio.get_running_loop().time()
                if response.status_code == 429:
                    raise TefasThrottled(f"{endpoint} returned HTTP 429")
                response.raise_for_status()
                # A throttle also arrives as HTTP 200 carrying a fault envelope,
                # so the body is inspected here rather than several frames later
                # where it would read as an empty result.
                payload = response.json()
                raise_for_fault(payload)
                return payload
            except (TefasThrottled, httpx.HTTPError) as exc:
                last = exc
                if attempt == self._max_attempts:
                    break
                wait = self._throttle_backoff_s if isinstance(exc, TefasThrottled) else self._pace_s * attempt
                logger.warning(
                    "tefas_request_retry",
                    endpoint=endpoint,
                    attempt=attempt,
                    wait_s=wait,
                    # An httpx timeout stringifies to "", which says nothing
                    # about what happened; the class name is the part that does.
                    error=f"{type(exc).__name__}: {exc}",
                )
                await asyncio.sleep(wait)
        raise TefasFault(f"{endpoint} failed after {self._max_attempts} attempts: {last}") from last

    async def fetch_month(self, first: date, last: date) -> list[FundDailyRow]:
        """Every fund's every session inside one calendar month.

        Refuses a straddling window rather than returning the empty list the API
        would answer with — a caller that got ``[]`` back could not tell the
        difference between a bad range and a dead month.
        """
        if (first.year, first.month) != (last.year, last.month):
            raise ValueError(f"window {first}..{last} crosses a month boundary; use calendar_month_windows()")
        payload = await self._post(
            "fonGnlBlgSiraliGetir",
            {
                "fonTipi": FUND_TYPE,
                "fonKodu": None,
                "aramaMetni": None,
                "fonTurKod": None,
                "fonGrubu": None,
                "sfonTurKod": None,
                "basTarih": first.strftime("%Y%m%d"),
                "bitTarih": last.strftime("%Y%m%d"),
                "basSira": 1,
                "bitSira": _PAGE_ROWS,
                "fonTurAciklama": None,
                "dil": "TR",
                "kurucuKod": None,
            },
        )
        rows = parse_daily(payload)
        logger.info(
            "tefas_month_fetched",
            first=first.isoformat(),
            last=last.isoformat(),
            rows=len(rows),
            funds=len({r.fon_kodu for r in rows}),
            sessions=len({r.tarih for r in rows}),
        )
        return rows

    async def fetch_returns(self, *, kurucu_kodu: str | None = None) -> list[FundReturnRow]:
        """Period returns for the TEFAS-traded universe, or one founder's slice.

        Passing ``kurucu_kodu`` is how a fund is attributed to its portfolio
        company: the daily endpoint accepts the same parameter but ignores it,
        so this is the only call that actually filters.
        """
        payload = await self._post(
            "fonGetiriBazliBilgiGetir",
            {
                "dil": "TR",
                "fonTipi": FUND_TYPE,
                "kurucuKodu": kurucu_kodu,
                "sfonTurKod": None,
                "fonTurAciklama": None,
                "islem": 1,
                "fonTurKod": None,
                "fonGrubu": None,
                "donemGetiri1a": "1",
                "donemGetiri3a": "1",
                "donemGetiri6a": "1",
                "donemGetiri1y": "1",
                "donemGetiriyb": "1",
                "donemGetiri3y": "1",
                "donemGetiri5y": "1",
                "basTarih": None,
                "bitTarih": None,
                "calismaTipi": 2,
                "getiriOrani": "1",
            },
        )
        return parse_returns(payload)

    async def fetch_founders(self) -> list[tuple[str, str]]:
        """``(kurucuKodu, unvan)`` for every portfolio company."""
        payload = await self._post("fonKurucuGetir", {"dil": "TR", "fonTipi": FUND_TYPE})
        out: list[tuple[str, str]] = []
        for raw in unwrap(payload):
            code = str(raw.get("kurucuKodu") or "").strip().upper()
            name = str(raw.get("kurucuUnvan") or "").strip()
            if code and name:
                out.append((code, name))
        return out

    async def fetch_benchmarks(self, *, reference_fund: str, periyod: int = 12) -> list[BenchmarkRow]:
        """Yardstick returns over ``periyod`` months.

        A fund code is required by the endpoint but does not change the answer,
        so any live fund serves as the reference.
        """
        payload = await self._post(
            "fonProfilDtyGetir", {"dil": "TR", "fonKodu": reference_fund, "periyod": str(periyod)}
        )
        return parse_benchmarks(payload)
