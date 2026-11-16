"""FINRA short-side feeds: pure parsers plus the thinnest possible clients.

Two feeds, both public and unauthenticated, and they answer different halves of
the same question:

* **Consolidated short interest** (``api.finra.org``) — the semi-monthly *stock*:
  how many shares are actually short, what that was last time, and how many days
  of average volume it would take to buy back. Partitioned by ``settlementDate``,
  which is also the only field the API will filter on for free, so every query
  names one settlement.

* **Reg SHO daily short volume** (``cdn.finra.org``) — the daily *flow*: how much
  of a session's consolidated volume printed short. One pipe-delimited file per
  session, every CNMS symbol in it.

Parsing is separated from fetching so the transforms are testable from saved
fixtures without a network. Both parsers are deliberately lenient about rows
they do not understand: FINRA files carry footer lines and occasional blank
fields, and refusing the whole file over one malformed row would mean a day with
no short-side evidence at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

SHORT_INTEREST_URL = "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"
REG_SHO_URL_TEMPLATE = "https://cdn.finra.org/equity/regsho/daily/CNMSshvol{date}.txt"

#: FINRA caps a single response; anything larger must page with ``offset``.
_PAGE_LIMIT = 5000
#: Venue codes we keep. OTC names are excluded: Alpaca does not carry usable
#: data for most of them, and a scan row whose price feed is empty is worse
#: than a missing row.
LISTED_MARKET_CLASSES = frozenset({"NYSE", "NNM", "SC", "AMEX", "ARCA", "BZX"})

#: Statuses that mean "this session has no file", not "something went wrong".
#: 403 is in here because the CDN is an S3 bucket without list permission: an
#: object that does not exist yet answers Forbidden rather than Not Found.
#: Today's file, before FINRA publishes it, is the common case — treating that
#: as an error logged a failure every cycle for a condition that resolves itself.
_ABSENT_FILE_STATUSES = frozenset({403, 404})


@dataclass(frozen=True)
class ShortInterestRow:
    """One symbol's short position at one semi-monthly settlement."""

    symbol: str
    settlement_date: date
    market_class: str | None
    issue_name: str | None
    short_qty: int
    previous_short_qty: int | None
    avg_daily_volume: int | None
    days_to_cover: float | None
    change_pct: float | None


@dataclass(frozen=True)
class ShortVolumeRow:
    """One symbol's short-printed share of one session's consolidated volume."""

    symbol: str
    trade_date: date
    short_volume: int
    short_exempt_volume: int
    total_volume: int


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        # Reg SHO volumes carry fractional shares (e.g. 261283.883609).
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_short_interest(payload: list[dict[str, Any]]) -> list[ShortInterestRow]:
    """Map the API's JSON rows, dropping ones with no usable short position."""
    rows: list[ShortInterestRow] = []
    for raw in payload:
        symbol = str(raw.get("symbolCode") or "").strip().upper()
        short_qty = _as_int(raw.get("currentShortPositionQuantity"))
        settlement = str(raw.get("settlementDate") or "")
        if not symbol or short_qty is None or not settlement:
            continue
        try:
            settlement_date = date.fromisoformat(settlement[:10])
        except ValueError:
            continue
        rows.append(
            ShortInterestRow(
                symbol=symbol,
                settlement_date=settlement_date,
                market_class=(str(raw.get("marketClassCode")).strip() if raw.get("marketClassCode") else None),
                issue_name=(str(raw.get("issueName")).strip() if raw.get("issueName") else None),
                short_qty=short_qty,
                previous_short_qty=_as_int(raw.get("previousShortPositionQuantity")),
                avg_daily_volume=_as_int(raw.get("averageDailyVolumeQuantity")),
                days_to_cover=_as_float(raw.get("daysToCoverQuantity")),
                change_pct=_as_float(raw.get("changePercent")),
            )
        )
    return rows


def parse_reg_sho(text: str) -> list[ShortVolumeRow]:
    """Parse one daily Reg SHO file.

    Header line is ``Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market``
    and the file ends with a record-count footer, which fails the field parse and
    is skipped like any other unusable line.
    """
    rows: list[ShortVolumeRow] = []
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) < 5 or parts[0] == "Date":
            continue
        try:
            trade_date = date(int(parts[0][0:4]), int(parts[0][4:6]), int(parts[0][6:8]))
        except (ValueError, IndexError):
            continue
        symbol = parts[1].strip().upper()
        short_volume = _as_int(parts[2])
        total_volume = _as_int(parts[4])
        if not symbol or short_volume is None or total_volume is None or total_volume <= 0:
            continue
        rows.append(
            ShortVolumeRow(
                symbol=symbol,
                trade_date=trade_date,
                short_volume=short_volume,
                short_exempt_volume=_as_int(parts[3]) or 0,
                total_volume=total_volume,
            )
        )
    return rows


class FinraClient:
    """HTTP access to both feeds. Owns no state beyond its timeout."""

    def __init__(self, *, timeout_s: float = 60.0) -> None:
        self._timeout_s = timeout_s

    async def fetch_short_interest(
        self,
        *,
        start: date,
        end: date,
        min_days_to_cover: float,
        min_avg_daily_volume: int,
        max_rows: int = 20_000,
    ) -> list[ShortInterestRow]:
        """Every settlement in ``[start, end]``, filtered SERVER-side.

        A date RANGE rather than a named settlement on purpose: FINRA settles on
        the 15th and the last business day and publishes about eight business
        days later, so any client that computes the "current" settlement date is
        maintaining a second calendar that will drift. Asking for a window and
        keeping whatever comes back cannot drift.

        The thresholds are pushed into the query rather than applied after: an
        unfiltered settlement is tens of thousands of rows including every OTC
        shell, none of which can reach the scan anyway.
        """
        collected: list[ShortInterestRow] = []
        offset = 0
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            while offset < max_rows:
                body = {
                    "limit": _PAGE_LIMIT,
                    "offset": offset,
                    "dateRangeFilters": [
                        {
                            "fieldName": "settlementDate",
                            "startDate": start.isoformat(),
                            "endDate": end.isoformat(),
                        }
                    ],
                    "compareFilters": [
                        {
                            "fieldName": "daysToCoverQuantity",
                            "fieldValue": str(min_days_to_cover),
                            "compareType": "gte",
                        },
                        {
                            "fieldName": "averageDailyVolumeQuantity",
                            "fieldValue": str(min_avg_daily_volume),
                            "compareType": "gte",
                        },
                    ],
                }
                response = await client.post(SHORT_INTEREST_URL, json=body, headers={"Accept": "application/json"})
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, list) or not payload:
                    break
                collected.extend(parse_short_interest(payload))
                if len(payload) < _PAGE_LIMIT:
                    break
                offset += _PAGE_LIMIT
        return collected

    async def fetch_short_volume(self, trade_date: date) -> list[ShortVolumeRow]:
        """One session's Reg SHO file. Empty list when the session has no file.

        A missing file is the normal state for a holiday, a weekend, or a session
        FINRA has not published yet — so it is not an error, and the caller keeps
        the day unmarked and tries again later.
        """
        url = REG_SHO_URL_TEMPLATE.format(date=trade_date.strftime("%Y%m%d"))
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            response = await client.get(url)
        if response.status_code in _ABSENT_FILE_STATUSES:
            logger.debug("finra_reg_sho_absent", trade_date=trade_date.isoformat(), status=response.status_code)
            return []
        response.raise_for_status()
        return parse_reg_sho(response.text)
