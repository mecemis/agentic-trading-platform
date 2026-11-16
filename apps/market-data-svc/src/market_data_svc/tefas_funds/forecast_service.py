"""Recording forward calls, and settling them once their horizon has run.

The write side is deliberately dumb: whatever the model said, stored verbatim
with the fund's price on that day frozen alongside it. The read side is where
the judgement lives, in :mod:`forecasting`.

Scoring runs on the daily fund cycle rather than on demand. A call comes due on
a date nobody is watching — three months, a year, thirty months after it was
made — and a scoreboard that only updated when someone opened the page would
show a hit rate that depended on when it was looked at.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from market_data_svc.tefas_funds import forecasting, repository
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: The deposit benchmark window a call is judged against. Twelve months, the
#: same window the Sharpe ratio reads, because it is the only one TEFAS
#: publishes across the whole period.
_CASH_PERIOD_MONTHS = 12

#: How far past its due date the scorer will look for a session. TEFAS does not
#: publish on holidays, and a fund that has stopped reporting for longer than
#: this is a different problem than a late NAV.
_PRICE_GRACE_DAYS = 10

#: Which prompt produced a call. Kept apart in the scoreboard because they are
#: different methods — one ranks a board of funds, the other reasons about one
#: fund's exposure — and merged into a single hit rate, a good one would hide a
#: bad one.
SOURCE_BOARD = "radar"
SOURCE_FUND = "fon"

#: The single-fund read speaks in standings; the log speaks in directions.
#: ``mixed`` and ``insufficient`` are deliberately absent: "ahead of peers but
#: behind cash" is not a cash-relative call, and "the data does not support a
#: view" is a refusal. Logging either as a direction would invent a claim the
#: model did not make — and, worse, let a model that declines to answer collect
#: hits from the tie band.
_STANDING_TO_DIRECTION: dict[str, str] = {
    "beats_cash": "nakdi_yener",
    "trails_cash": "geride_kalir",
    "matches_cash": "nakde_esit",
}


def rows_for_storage(
    payload: dict[str, Any],
    *,
    now: datetime,
    prices: dict[str, tuple[date, float]],
    backend: str | None,
    model: str | None,
    prompt_version: str | None,
    kaynak: str = SOURCE_BOARD,
) -> list[dict[str, Any]]:
    """Flatten one forecast into a row per fund per horizon.

    A row per horizon rather than per fund: the three calls come due on three
    different dates and resolve independently, and storing them together would
    force the scorer to either wait thirty months to settle the short call or
    rewrite the row three times.
    """
    rows: list[dict[str, Any]] = []
    for candidate in payload.get("candidates") or []:
        code = str(candidate.get("fon_kodu") or "")
        if not code:
            continue
        base = prices.get(code)
        for ufuk, field in (("kisa", "kisa_vade"), ("orta", "orta_vade"), ("uzun", "uzun_vade")):
            direction = candidate.get(field)
            if not direction:
                continue
            rows.append(
                {
                    "fon_kodu": code,
                    "yapildi": now,
                    "ufuk": ufuk,
                    "kaynak": kaynak,
                    "yon": str(direction),
                    "guven": str(candidate.get("conviction") or ""),
                    "dayanak": ",".join(str(b) for b in (candidate.get("evidence_basis") or [])) or None,
                    "gerekce": candidate.get("case") or None,
                    "baz_fiyat": base[1] if base else None,
                    "baz_tarih": base[0] if base else None,
                    "backend": backend,
                    "model": model,
                    "prompt_version": prompt_version,
                }
            )
    return rows


def rows_from_outlook(
    payload: dict[str, Any],
    *,
    fon_kodu: str,
    now: datetime,
    price: tuple[date, float] | None,
    backend: str | None,
    model: str | None,
    prompt_version: str | None,
) -> list[dict[str, Any]]:
    """Turn one fund's three horizon views into scorable calls.

    A horizon whose stance is a refusal or a peer comparison produces no row.
    That is the point of the mapping being partial: the log should contain the
    calls the model actually made, and nothing else.
    """
    rows: list[dict[str, Any]] = []
    for ufuk, field in (("kisa", "kisa_vade"), ("orta", "orta_vade"), ("uzun", "uzun_vade")):
        view = payload.get(field) or {}
        direction = _STANDING_TO_DIRECTION.get(str(view.get("stance") or ""))
        if direction is None:
            continue
        rows.append(
            {
                "fon_kodu": fon_kodu,
                "yapildi": now,
                "ufuk": ufuk,
                "kaynak": SOURCE_FUND,
                "yon": direction,
                "guven": str(view.get("conviction") or ""),
                # The drivers, not the fund's record: what the read says moves
                # this exposure over this horizon.
                "dayanak": ",".join(str(d) for d in (view.get("drivers") or []))[:2000] or None,
                "gerekce": view.get("reasoning") or None,
                "baz_fiyat": price[1] if price else None,
                "baz_tarih": price[0] if price else None,
                "backend": backend,
                "model": model,
                "prompt_version": prompt_version,
            }
        )
    return rows


async def record_outlook(
    payload: dict[str, Any],
    *,
    fon_kodu: str,
    now: datetime,
    backend: str | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> dict[str, Any]:
    """Log the horizon views from one fund's read. Returns what was stored."""
    async with get_session() as session:
        price = await repository.fetch_latest_price(session, fon_kodu=fon_kodu)
        rows = rows_from_outlook(
            payload,
            fon_kodu=fon_kodu,
            now=now,
            price=price,
            backend=backend,
            model=model,
            prompt_version=prompt_version,
        )
        written = await repository.insert_forecasts(session, rows)
    # Offered minus stored is either a refused horizon or a same-day re-read;
    # both are reported rather than presented as a fresh log entry.
    logger.info(
        "fund_outlook_recorded",
        fon_kodu=fon_kodu,
        rows=written,
        calls=len(rows),
        skipped_horizons=3 - len(rows),
    )
    return {"logged": written, "calls": len(rows), "skipped_horizons": 3 - len(rows)}


async def record(
    payload: dict[str, Any],
    *,
    now: datetime,
    backend: str | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
    kaynak: str = SOURCE_BOARD,
) -> int:
    """Log every call in one forecast. Returns the number of rows written."""
    codes = [str(c.get("fon_kodu")) for c in (payload.get("candidates") or []) if c.get("fon_kodu")]
    prices: dict[str, tuple[date, float]] = {}
    async with get_session() as session:
        for code in codes:
            found = await repository.fetch_latest_price(session, fon_kodu=code)
            if found is not None:
                prices[code] = found
        rows = rows_for_storage(
            payload,
            now=now,
            prices=prices,
            backend=backend,
            model=model,
            prompt_version=prompt_version,
            kaynak=kaynak,
        )
        written = await repository.insert_forecasts(session, rows)
    # A call stored without a base price can never be scored, so it is counted
    # here rather than discovered as a permanently pending row months later.
    unpriced = sum(1 for row in rows if row["baz_fiyat"] is None)
    logger.info("fund_forecast_recorded", rows=written, funds=len(codes), unpriced=unpriced)
    return written


async def score_due(*, today: date, now: datetime) -> dict[str, Any]:
    """Settle every call whose horizon has elapsed.

    A call whose fund has stopped publishing is left pending rather than scored
    against a stale price: delisting is not evidence the direction was wrong.
    """
    scored = 0
    skipped = 0
    async with get_session() as session:
        cash_rate = await repository.fetch_benchmark_return(session, kod="MEVDUAT FAIZI", periyod=_CASH_PERIOD_MONTHS)
        inflation = await repository.fetch_benchmark_return(session, kod="TUFE", periyod=_CASH_PERIOD_MONTHS)
        for ufuk, days in forecasting.HORIZON_DAYS.items():
            due = await repository.fetch_unscored_forecasts(session, ufuk=ufuk, elapsed_days=days, today=today)
            for row in due:
                base_date = row["baz_tarih"]
                later = await repository.fetch_price_on_or_after(
                    session, fon_kodu=row["fon_kodu"], since=base_date + timedelta(days=days)
                )
                if later is None or (later[0] - base_date).days > days + _PRICE_GRACE_DAYS:
                    skipped += 1
                    continue
                realised = forecasting.realised_return_pct(base_price=float(row["baz_fiyat"]), later_price=later[1])
                if realised is None:
                    skipped += 1
                    continue
                elapsed = forecasting.elapsed_days(base_date, later[0])
                cash_pct = forecasting.cash_return_pct(annual_rate_pct=cash_rate, days=elapsed)
                inflation_pct = forecasting.cash_return_pct(annual_rate_pct=inflation, days=elapsed)
                hit = forecasting.judge(
                    str(row["yon"]),
                    realised_pct=realised,
                    cash_pct=cash_pct,
                    inflation_pct=inflation_pct,
                )
                await repository.score_forecast(
                    session,
                    forecast_id=int(row["id"]),
                    realised_pct=realised,
                    cash_pct=cash_pct,
                    hit=hit,
                    now=now,
                )
                scored += 1
    if scored or skipped:
        logger.info("fund_forecasts_scored", scored=scored, skipped=skipped)
    return {"scored": scored, "skipped": skipped}
