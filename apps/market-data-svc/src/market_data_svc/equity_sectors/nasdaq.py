"""The investable universe with its sector tag, from the Nasdaq screener.

One request returns every US-listed name with sector, industry, market cap, last
sale and volume — about 7200 rows. That is the only free source found that maps
tickers onto sectors in bulk; SEC SIC codes are official but per-company (one
request each) and their vintage industry taxonomy does not line up with how the
market is actually traded.

Parsing is separated from fetching so the transform is testable from a saved
payload. Rows are filtered on the way in rather than stored wholesale: a scan
that ranks companies has no use for a 12M-dollar shell whose price series is
mostly gaps, and 4000 of them would dominate every "highest relative strength"
list purely by being noisy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from market_data_svc.equity_sectors.sectors import sector_key_for_screener_label
from platform_observability import get_logger

logger = get_logger(__name__)

SCREENER_URL = "https://api.nasdaq.com/api/screener/stocks?tableonly=false&limit=25&offset=0&download=true"
#: The screener refuses a bare client; an honest browser-shaped UA is required.
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) cryptoplatform-research/0.1",
    "Accept": "application/json",
}

#: Floors. Market cap keeps out shells; price keeps out sub-2-dollar names whose
#: percentage moves are tick artefacts rather than re-ratings. Deliberately
#: permissive on cap — the operator asked for mid and small caps, which is where
#: the "which company re-rates" question usually has its answer.
MIN_MARKET_CAP_USD = 300_000_000.0
MIN_PRICE_USD = 2.0


@dataclass(frozen=True)
class UniverseRow:
    """One investable name, already mapped onto a tracked sector."""

    symbol: str
    name: str | None
    sector_key: str | None
    screener_sector: str | None
    industry: str | None
    country: str | None
    market_cap: float | None
    last_sale: float | None
    day_volume: int | None
    ipo_year: int | None


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace("$", "").replace(",", "").replace("%", "")
    if not text or text in {"NA", "N/A", "--"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _as_int(value: Any) -> int | None:
    parsed = _as_float(value)
    return None if parsed is None else int(parsed)


def parse_universe(
    payload: dict[str, Any],
    *,
    min_market_cap: float = MIN_MARKET_CAP_USD,
    min_price: float = MIN_PRICE_USD,
) -> list[UniverseRow]:
    """Map the screener payload, dropping rows the scan cannot use.

    A symbol carrying a character the platform's symbol handling cannot express
    (``/`` and ``^`` mark preferred shares, warrants and units) is dropped here
    rather than failing later in a bar request — those instruments are not the
    common stock the analysis is about anyway.
    """
    rows = ((payload.get("data") or {}).get("rows")) or []
    out: list[UniverseRow] = []
    for raw in rows:
        symbol = str(raw.get("symbol") or "").strip().upper()
        if not symbol or any(ch in symbol for ch in "/^. "):
            continue
        market_cap = _as_float(raw.get("marketCap"))
        price = _as_float(raw.get("lastsale"))
        if market_cap is None or market_cap < min_market_cap:
            continue
        if price is None or price < min_price:
            continue
        screener_sector = (str(raw.get("sector")).strip() or None) if raw.get("sector") else None
        out.append(
            UniverseRow(
                symbol=symbol,
                name=(str(raw.get("name")).strip() or None) if raw.get("name") else None,
                sector_key=sector_key_for_screener_label(screener_sector),
                screener_sector=screener_sector,
                industry=(str(raw.get("industry")).strip() or None) if raw.get("industry") else None,
                country=(str(raw.get("country")).strip() or None) if raw.get("country") else None,
                market_cap=market_cap,
                last_sale=price,
                day_volume=_as_int(raw.get("volume")),
                ipo_year=_as_int(raw.get("ipoyear")),
            )
        )
    return out


class NasdaqScreenerClient:
    """Single-call access to the screener."""

    def __init__(self, *, timeout_s: float = 60.0) -> None:
        self._timeout_s = timeout_s

    async def fetch_universe(self) -> list[UniverseRow]:
        async with httpx.AsyncClient(timeout=self._timeout_s, headers=_HEADERS) as client:
            response = await client.get(SCREENER_URL)
        response.raise_for_status()
        rows = parse_universe(response.json())
        logger.info("equity_universe_fetched", kept=len(rows))
        return rows
