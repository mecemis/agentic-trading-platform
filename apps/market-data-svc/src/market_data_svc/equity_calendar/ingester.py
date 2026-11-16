"""Keeps the earnings and dividend agenda current.

One request per calendar day per feed, which is what the endpoint offers — there
is no range form. The window deliberately reaches BACKWARD as well as forward:
Nasdaq drops a date once it has passed, so a report day that is not captured
while it is still upcoming is gone, and with it the ability to ask later what
the stock did on it. The backward tail is the cheapest possible insurance
against a cycle that was missed while the service was down.

Politeness matters more here than speed. A day is ~40 rows and the whole window
is a few dozen requests, so they are spaced rather than fired in parallel: this
is a public endpoint used by consent, not an API with a quota to spend.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal

import httpx

from market_data_svc.equity_calendar import history, nasdaq, repository
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)


class EquityCalendarIngester:
    """Fetches the agenda window on a slow loop."""

    def __init__(
        self,
        *,
        base_url: str = nasdaq.NASDAQ_API,
        days_back: int = 10,
        days_forward: int = 28,
        interval_s: float = 21_600.0,
        request_timeout_s: float = 20.0,
        request_spacing_s: float = 1.0,
        history_symbol_limit: int = 400,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._days_back = days_back
        self._days_forward = days_forward
        self._interval_s = interval_s
        self._request_timeout_s = request_timeout_s
        self._request_spacing_s = request_spacing_s
        #: One request per company, so the set is bounded to the names actually
        #: on the agenda rather than the whole market.
        self._history_symbol_limit = history_symbol_limit
        self._transport = transport
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("equity_calendar_ingester_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="equity-calendar-ingest")
        logger.info("equity_calendar_ingester_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("equity_calendar_ingester_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("equity_calendar_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    def _window(self, today: date) -> list[date]:
        start = today - timedelta(days=self._days_back)
        return [start + timedelta(days=offset) for offset in range(self._days_back + self._days_forward + 1)]

    async def run_once(self) -> dict[str, int]:
        now = get_clock().now()
        days = self._window(now.date())
        earnings_written = 0
        dividends_written = 0
        failed_days = 0

        async with httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._request_timeout_s,
            headers={"User-Agent": nasdaq.BROWSER_UA, "Accept": "application/json"},
            transport=self._transport,
        ) as client:
            for day in days:
                # A weekend has no rows in either feed; skipping them is a third
                # of the requests saved for nothing lost.
                if day.weekday() >= 5:
                    continue
                try:
                    earnings = await nasdaq.fetch_earnings(client, day=day)
                    dividends = await nasdaq.fetch_dividends(client, day=day)
                except Exception as exc:  # noqa: BLE001 — one bad day must not sink the window
                    failed_days += 1
                    logger.warning("equity_calendar_day_failed", day=day.isoformat(), error=str(exc))
                    continue

                async with get_session() as session:
                    earnings_written += await repository.upsert_earnings(session, events=earnings, now=now)
                    dividends_written += await repository.upsert_dividends(session, events=dividends, now=now)
                    await session.commit()

                if self._request_spacing_s > 0:
                    await asyncio.sleep(self._request_spacing_s)

        logger.info(
            "equity_calendar_cycle",
            days=len(days),
            earnings=earnings_written,
            dividends=dividends_written,
            failed_days=failed_days,
        )

        quarters = await self.refresh_history(now.date())
        return {
            "earnings": earnings_written,
            "dividends": dividends_written,
            "failed_days": failed_days,
            "quarters": quarters,
        }

    async def _upcoming_symbols(self, today: date) -> list[str]:
        """Companies with a report ahead of them, most imminent first.

        Bounded on purpose: history costs one request per company, and a name
        reporting in three weeks is worth knowing about long before a name that
        reported last month.
        """
        async with get_session() as session:
            rows = await repository.upcoming_symbols(
                session, start=today, end=today + timedelta(days=self._days_forward), limit=self._history_symbol_limit
            )
        return rows

    async def refresh_history(self, today: date) -> int:
        """Fetch reported quarters for the upcoming names and measure each move.

        Fail-soft per symbol: an unknown ticker answers with an empty table
        rather than an error, and one company's bad response must not cost the
        rest of the agenda its history.
        """
        symbols = await self._upcoming_symbols(today)
        if not symbols:
            return 0

        now = get_clock().now()
        written = 0
        async with httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._request_timeout_s,
            headers={"User-Agent": nasdaq.BROWSER_UA, "Accept": "application/json"},
            transport=self._transport,
        ) as client:
            for symbol in symbols:
                try:
                    results = await history.fetch_surprise(client, symbol=symbol)
                except Exception as exc:  # noqa: BLE001 — one bad symbol must not sink the pass
                    logger.warning("equity_earnings_history_failed", symbol=symbol, error=str(exc))
                    continue
                if not results:
                    continue

                measured = []
                async with get_session() as session:
                    for result in results:
                        move = await repository.report_move(session, symbol=symbol, report_date=result.report_date)
                        measured.append(_with_move(result, move))
                    written += await repository.upsert_history(session, results=measured, now=now)
                    await repository.upsert_reaction(session, summary=history.summarize(symbol, measured), now=now)
                    await session.commit()

                if self._request_spacing_s > 0:
                    await asyncio.sleep(self._request_spacing_s)

        logger.info("equity_earnings_history_cycle", symbols=len(symbols), quarters=written)
        return written


def _with_move(result: history.EarningsResult, move: dict[str, object] | None) -> history.EarningsResult:
    """Attach the measured reaction to a reported quarter.

    Both windows are kept. The session-only move is what a pre-open reporter
    experienced; the spanning move contains the reaction either way, and the
    history does not say which kind of reporter this was.
    """
    if move is None:
        return result
    prev = move.get("prev_close")
    close = move.get("close")
    nxt = move.get("next_close")
    if prev in (None, 0):
        return result

    prev_dec = Decimal(str(prev))
    session_pct = (Decimal(str(close)) - prev_dec) / prev_dec * 100 if close is not None else None
    span_pct = (Decimal(str(nxt)) - prev_dec) / prev_dec * 100 if nxt is not None else None
    return history.EarningsResult(
        symbol=result.symbol,
        report_date=result.report_date,
        fiscal_quarter_end=result.fiscal_quarter_end,
        actual_eps=result.actual_eps,
        consensus_eps=result.consensus_eps,
        surprise_pct=result.surprise_pct,
        move_session_pct=session_pct,
        move_span_pct=span_pct,
    )
