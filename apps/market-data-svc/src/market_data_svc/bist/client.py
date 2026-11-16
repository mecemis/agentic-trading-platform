"""Reading Borsa İstanbul from the two free sources that actually answer.

Four were tried. Yahoo Finance refuses this network outright (429, cookie and
crumb flow included). İş Yatırım's documented-looking endpoints — HisseYuzeysel,
IndexComp, HisseTekno — all return 401. What works is exactly the two calls the
İş Yatırım stock page makes for itself, plus KAP's company list for identity.

Two traps are worth stating before the code.

**The 401 is a Referer check, not authentication.** Every endpoint here answers
``401 UNAUTHORIZED`` to a request without a Referer pointing at the stock page,
and answers fully with one. There is no key, no session and no cookie.

**An unknown method name returns 200 with an empty body.** ``ChartData.aspx``
does not 404 a method it does not have; it returns success and nothing. So a
typo in an endpoint name looks exactly like a stock with no history, and only
the two names sniffed off the live page are real.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from market_data_svc.bist.financials import (
    FINANCIAL_GROUPS,
    PERIODS,
    FinancialLine,
    pad_periods,
    parse_financials,
)
from market_data_svc.bist.sectors import SECTORS_URL, SectorAssignment, parse_sectors
from platform_observability import get_logger

logger = get_logger(__name__)

_ISY = "https://www.isyatirim.com.tr/_layouts/15/Isyatirim.Website/Common/Data.aspx"
#: Financial statements. Same host and the same Referer rule; a different path
#: casing than the chart endpoint because that is what the live page requests.
_ISY_MALI = "https://www.isyatirim.com.tr/_layouts/15/IsYatirim.Website/Common/Data.aspx/MaliTablo"
_ISY_CHART = "https://www.isyatirim.com.tr/_Layouts/15/IsYatirim.Website/Common/ChartData.aspx"
_KAP_COMPANIES = "https://www.kap.org.tr/tr/bist-sirketler"

#: Every timestamp the source emits is Istanbul-local: a daily point is
#: midnight +03:00, an hourly one is 10:00 +03:00. Read as UTC, midnight lands
#: on the PREVIOUS day and every session in the table is labelled one day early
#: — which is exactly what happened to the first 495k rows written here.
ISTANBUL = ZoneInfo("Europe/Istanbul")

#: Borsa İstanbul's continuous session ends at 18:10 local. The grace covers the
#: closing auction and the source's own lag before the day's close settles.
_SESSION_SETTLED_AT = time(18, 20)

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)

#: Daily bars. The endpoint takes minutes; 1440 is one session.
_PERIOD_DAILY = 1440

#: Hourly bars, stamped at the top of each session hour (10:00-18:00 local).
_PERIOD_HOURLY = 60

#: KAP's page is server-rendered React, so the company list arrives as escaped
#: JSON inside the streamed payload rather than from an API. Matching the two
#: fields together keeps a title bound to its own ticker: the flat lists drift
#: apart the moment one company carries two stock codes, which several do.
_KAP_ROW = re.compile(
    r'\\"kapMemberTitle\\":\\"(?P<unvan>[^"\\]{3,200})\\".{0,400}?'
    r'\\"stockCode\\":\\"(?P<codes>[A-Z0-9,\s]{3,60})\\"'
    r'(?:.{0,200}?\\"cityName\\":\\"(?P<sehir>[^"\\]{0,64})\\")?'
    r'.{0,300}?\\"kapMemberType\\":\\"(?P<tip>[A-Z]{2,8})\\"',
    re.DOTALL,
)


class BistFault(RuntimeError):
    """The source answered, but not with data this lane can use."""


@dataclass(frozen=True)
class BistCompany:
    """One KAP-registered company, and the ticker(s) it trades under."""

    ticker: str
    unvan: str | None
    sehir: str | None
    uye_tipi: str | None


@dataclass(frozen=True)
class BistQuote:
    """A live snapshot. NOT a completed session.

    ``kapanis`` here is the source's ``dayClose``, which during trading hours is
    the last traded price and before the open is yesterday's close. Stored as a
    session it would write an intraday tick as the day's official close, or
    worse, copy yesterday's number onto today's date. So the ingester takes
    closes from the history endpoint — which only ever contains finished
    sessions — and uses this snapshot solely to enrich the row whose date
    matches ``guncelleme``.
    """

    ticker: str
    #: When the source says this snapshot was taken. The only thing that says
    #: which session it actually belongs to.
    guncelleme: datetime | None
    kapanis: float | None
    acilis: float | None
    yuksek: float | None
    dusuk: float | None
    hacim: float | None
    islem_adedi: float | None
    piyasa_degeri: float | None
    fiili_dolasim: float | None


def _num(value: Any) -> float | None:
    """A number, or nothing. Zero is treated as absent for prices only by the
    caller — here it is passed through, because a zero volume is a real fact
    about a session while a zero price never is."""
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _positive(value: Any) -> float | None:
    """A price. Zero means "not quoted yet", which is not a price.

    İş Yatırım reports 0 for last/high/low before the session opens, and the
    fund lane has already been bitten once by reading such a zero as a real
    quote — it valued a holding at a total loss.
    """
    parsed = _num(value)
    return parsed if parsed is not None and parsed > 0 else None


def parse_companies(html: str) -> list[BistCompany]:
    """Pull the company list out of KAP's rendered page.

    A company with several stock codes yields one row per code, all sharing the
    title: they are separate tradeable lines and the price source treats them
    as such.
    """
    out: list[BistCompany] = []
    seen: set[str] = set()
    for m in _KAP_ROW.finditer(html):
        for code in m.group("codes").split(","):
            ticker = code.strip().upper()
            if not ticker or ticker in seen:
                continue
            seen.add(ticker)
            out.append(
                BistCompany(
                    ticker=ticker,
                    unvan=(m.group("unvan") or "").strip() or None,
                    sehir=(m.group("sehir") or "").strip() or None,
                    uye_tipi=(m.group("tip") or "").strip() or None,
                )
            )
    return out


def _stamp(value: Any) -> datetime | None:
    """The source's ``updateDate``: ``2026-09-03T09:21:50.661+03``."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_quote(ticker: str, payload: Any) -> BistQuote | None:
    """One ``OneEndeks`` row into a session snapshot.

    Returns None where the symbol is not a traded line — the source says so by
    name (``EINVAL — Symbols X are not found``), which is a far better filter
    than guessing from the ticker's shape.
    """
    if isinstance(payload, dict) and payload.get("error"):
        return None
    rows = payload if isinstance(payload, list) else []
    if not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    close = _positive(row.get("dayClose")) or _positive(row.get("last"))
    if close is None:
        return None
    return BistQuote(
        ticker=ticker,
        guncelleme=_stamp(row.get("updateDate")),
        kapanis=close,
        acilis=_positive(row.get("open")),
        yuksek=_positive(row.get("high")),
        dusuk=_positive(row.get("low")),
        hacim=_num(row.get("volume")),
        islem_adedi=_num(row.get("quantity")),
        # 'equity' is the market capitalisation, not shareholders' equity — the
        # field name is the source's, and it is worth 306bn for ASELS.
        piyasa_degeri=_num(row.get("equity")),
        fiili_dolasim=_num(row.get("circulationShare")),
    )


def parse_hourly(ticker: str, payload: Any) -> list[tuple[datetime, float]]:
    """``[[epoch_ms, close], ...]`` into timestamped closes, Istanbul-local."""
    rows = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[tuple[datetime, float]] = []
    for item in rows:
        if not isinstance(item, list) or len(item) < 2:
            continue
        stamp, close = item[0], _positive(item[1])
        if close is None or not isinstance(stamp, (int, float)):
            continue
        out.append((datetime.fromtimestamp(stamp / 1000.0, tz=ISTANBUL), close))
    return out


def settled_hours(bars: list[tuple[datetime, float]], *, now: datetime) -> list[tuple[datetime, float]]:
    """Drop the hour still in progress.

    The newest hourly point during a session is the hour being traded right
    now, and its close is a live price rather than an hour's close. Stored as a
    closed bar it would be revised on the next pass — the same mistake the daily
    series makes with its in-progress session, one scale down.
    """
    current = now.astimezone(ISTANBUL).replace(minute=0, second=0, microsecond=0)
    return [(t, c) for t, c in bars if t < current]


def settled_sessions(closes: list[tuple[date, float]], *, now: datetime) -> list[tuple[date, float]]:
    """Drop the session still in progress.

    The history endpoint carries TODAY while the market is trading, so its last
    point is a live price, not a close. Stored as one it would put an intraday
    tick in the table as the day's official number. After 18:20 Istanbul the
    day has settled and the point is kept.
    """
    today = now.astimezone(ISTANBUL).date()
    settled_today = now.astimezone(ISTANBUL).time() >= _SESSION_SETTLED_AT
    return [(d, c) for d, c in closes if d < today or (d == today and settled_today)]


def parse_history(ticker: str, payload: Any) -> list[tuple[date, float]]:
    """``[[epoch_ms, close], ...]`` into dated closes.

    Dates are read in Istanbul time. The source stamps a daily point at local
    midnight, so reading it as UTC silently labels every session one day early.

    An unknown method name returns 200 with an empty body, so an empty list here
    means "no history" AND "you asked for an endpoint that does not exist" —
    which is why the endpoint names are never constructed dynamically.
    """
    rows = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[tuple[date, float]] = []
    for item in rows:
        if not isinstance(item, list) or len(item) < 2:
            continue
        stamp, close = item[0], _positive(item[1])
        if close is None or not isinstance(stamp, (int, float)):
            continue
        out.append((datetime.fromtimestamp(stamp / 1000.0, tz=ISTANBUL).date(), close))
    return out


class BistClient:
    """Paced access to the two sources. One in flight at a time, by design."""

    def __init__(self, *, timeout_s: float = 20.0, pace_s: float = 0.25, max_attempts: int = 3) -> None:
        self._timeout_s = timeout_s
        self._pace_s = pace_s
        self._max_attempts = max_attempts
        # The universe is walked one ticker at a time — 800 of them. Serialising
        # here rather than at the call sites is what keeps a well-meaning
        # gather() from turning the walk into a burst.
        self._lock = asyncio.Lock()

    def _headers(self, ticker: str) -> dict[str, str]:
        return {
            "User-Agent": _UA,
            # Without this every endpoint answers 401. It is the whole auth.
            "Referer": f"https://www.isyatirim.com.tr/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx?hisse={ticker}",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }

    async def _get(self, url: str, *, ticker: str) -> Any:
        last: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            async with self._lock:
                await asyncio.sleep(self._pace_s)
                try:
                    async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                        response = await client.get(url, headers=self._headers(ticker))
                except httpx.HTTPError as exc:
                    last = exc
                else:
                    if response.status_code == 401:
                        # Not transient and not retryable: the Referer is wrong.
                        raise BistFault(f"{ticker}: 401 — the Referer header was rejected")
                    if response.status_code >= 400:
                        last = BistFault(f"{ticker}: HTTP {response.status_code}")
                    elif not response.text.strip():
                        # 200 + empty body. Either no data, or an endpoint name
                        # that does not exist — indistinguishable, so say so.
                        return None
                    else:
                        try:
                            return response.json()
                        except ValueError as exc:
                            last = exc
            logger.warning("bist_request_retry", ticker=ticker, attempt=attempt, error=str(last))
            await asyncio.sleep(self._pace_s * attempt)
        raise BistFault(f"{ticker}: failed after {self._max_attempts} attempts: {last}")

    async def fetch_companies(self) -> list[BistCompany]:
        """Every KAP-registered company and its stock code(s)."""
        async with httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=True) as client:
            response = await client.get(_KAP_COMPANIES, headers={"User-Agent": _UA})
        if response.status_code >= 400:
            raise BistFault(f"KAP company list: HTTP {response.status_code}")
        companies = parse_companies(response.text)
        logger.info("bist_companies_fetched", companies=len(companies), bytes=len(response.text))
        return companies

    async def fetch_quote(self, ticker: str) -> BistQuote | None:
        payload = await self._get(f"{_ISY}/OneEndeks?endeks={ticker}", ticker=ticker)
        return parse_quote(ticker, payload)

    async def fetch_hourly(self, ticker: str, *, first: date, last: date) -> list[tuple[datetime, float]]:
        """Session-hour closes, read in Istanbul time.

        Same endpoint and the same close-only shape as the daily series; only
        the period differs. Timestamps land on the top of each trading hour
        (10:00 through 18:00 local), so unlike the daily points they are already
        unambiguous in any zone — but they are still decoded as Istanbul-local,
        because that is what the source means by them.
        """
        url = (
            f"{_ISY_CHART}/IndexHistoricalAll?period={_PERIOD_HOURLY}"
            f"&from={first.strftime('%Y%m%d')}000000&to={last.strftime('%Y%m%d')}235959&endeks={ticker}"
        )
        return parse_hourly(ticker, await self._get(url, ticker=ticker))

    async def fetch_history(self, ticker: str, *, first: date, last: date) -> list[tuple[date, float]]:
        url = (
            f"{_ISY_CHART}/IndexHistoricalAll?period={_PERIOD_DAILY}"
            f"&from={first.strftime('%Y%m%d')}000000&to={last.strftime('%Y%m%d')}235959&endeks={ticker}"
        )
        return parse_history(ticker, await self._get(url, ticker=ticker))

    async def fetch_sectors(self) -> list[SectorAssignment]:
        """Every listed ticker and its KAP sector, in one request."""
        async with httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=True) as client:
            response = await client.get(SECTORS_URL, headers={"User-Agent": _UA})
        if response.status_code >= 400:
            raise BistFault(f"KAP sector list: HTTP {response.status_code}")
        return parse_sectors(response.text)

    async def fetch_financials(
        self,
        ticker: str,
        *,
        grup: str,
        periods: list[tuple[int, int]],
    ) -> list[FinancialLine]:
        """One company-year of statements under one statement group.

        Returns an empty list both when the group is wrong and when the company
        filed nothing — the source does not distinguish them, and neither can
        this. :func:`resolve_group` is where the difference is established, by
        trying every candidate before concluding anything.
        """
        if not periods:
            return []
        # Four slots, always. Fewer returns success and an empty body.
        slots = pad_periods(periods)
        query = "&".join(f"year{index}={yil}&period{index}={ay}" for index, (yil, ay) in enumerate(slots, start=1))
        url = f"{_ISY_MALI}?companyCode={ticker}&exchange=TRY&financialGroup={grup}&{query}"
        payload = await self._get(url, ticker=ticker)
        return parse_financials(ticker, payload, grup=grup, periods=slots)

    async def resolve_group(self, ticker: str, *, yil: int) -> str | None:
        """Which statement group this company reports under, found by asking.

        An industrial answers ``XI_29`` and a bank answers ``UFRS``/``UFRS_K``;
        the wrong group returns success and an empty list, so a miss is not an
        error and must not be retried as one. ``None`` means every candidate was
        empty, which is the only evidence available that a company has no
        filings at all.
        """
        for grup in FINANCIAL_GROUPS:
            lines = await self.fetch_financials(ticker, grup=grup, periods=[(yil, ay) for ay in PERIODS])
            if lines:
                logger.info("bist_financial_group_resolved", ticker=ticker, grup=grup, lines=len(lines))
                return grup
        logger.info("bist_financial_group_unresolved", ticker=ticker, yil=yil)
        return None
