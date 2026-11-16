"""Read API for the earnings and dividend agenda."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.equity_calendar import repository
from platform_config import get_clock
from platform_config.database import get_session
from platform_models import EQUITY_EXCHANGES
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/equity-calendar", tags=["equity-calendar"])

#: A window wider than the feed reaches is answerable but pointless; a much
#: wider one invites a scan of the whole table for a screen showing two weeks.
MAX_WINDOW_DAYS = 120


def _iso(value: Any) -> str | None:
    """Dates and timestamps out of the driver, or None when nothing is stored."""
    return None if value is None else str(value.isoformat())


def _resolve_window(start: date | None, end: date | None, *, today: date) -> tuple[date, date]:
    resolved_start = start or today
    resolved_end = end or (resolved_start + timedelta(days=14))
    if resolved_end < resolved_start:
        raise HTTPException(status_code=422, detail="'to' must not precede 'from'")
    if (resolved_end - resolved_start).days > MAX_WINDOW_DAYS:
        raise HTTPException(status_code=422, detail=f"window may not exceed {MAX_WINDOW_DAYS} days")
    return resolved_start, resolved_end


@router.get("/earnings", summary="Scheduled US-equity earnings in a date window")
async def earnings(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
) -> dict[str, Any]:
    today = get_clock().now().date()
    window_start, window_end = _resolve_window(start, end, today=today)
    async with get_session() as session:
        rows = await repository.fetch_earnings(
            session, start=window_start, end=window_end, equity_exchanges=sorted(EQUITY_EXCHANGES)
        )
        cover = await repository.coverage(session)
    logger.info("equity_earnings_served", count=len(rows), start=window_start.isoformat())
    return {
        "from": window_start.isoformat(),
        "to": window_end.isoformat(),
        "count": len(rows),
        "events": rows,
        # The feed reaches about three weeks out and keeps no past. Saying how
        # far the stored agenda actually goes is what stops an empty tail
        # reading as "nothing is scheduled".
        "coverage": {
            "earliest": _iso(cover.get("earliest")),
            "latest": _iso(cover.get("latest")),
            "events": int(cover.get("events") or 0),
            "refreshed_at": _iso(cover.get("refreshed_at")),
        },
    }


@router.get("/dividends", summary="US-equity ex-dividend dates in a window")
async def dividends(
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
) -> dict[str, Any]:
    today = get_clock().now().date()
    window_start, window_end = _resolve_window(start, end, today=today)
    async with get_session() as session:
        rows = await repository.fetch_dividends(
            session, start=window_start, end=window_end, equity_exchanges=sorted(EQUITY_EXCHANGES)
        )
    logger.info("equity_dividends_served", count=len(rows), start=window_start.isoformat())
    return {
        "from": window_start.isoformat(),
        "to": window_end.isoformat(),
        "count": len(rows),
        "events": rows,
    }


@router.get("/history/{symbol}", summary="Reported quarters and the measured move around each")
async def history(symbol: str) -> dict[str, Any]:
    """What was expected, what came, and what the stock did about it.

    ``move_span_pct`` is the honest headline — measured from the close before
    the report to the close after it, so it contains the reaction whether the
    company reported before the open or after the close. ``move_session_pct``
    is the report-day move alone, which only describes a pre-open reporter.
    """
    ticker = symbol.strip().upper()
    async with get_session() as session:
        rows = await repository.fetch_history(session, symbol=ticker)
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"no reported quarters stored for {ticker!r} (the agenda fetches history for upcoming reporters)",
        )
    logger.info("equity_earnings_history_served", symbol=ticker, quarters=len(rows))
    return {"symbol": ticker, "count": len(rows), "quarters": rows}
