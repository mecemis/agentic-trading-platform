"""SQL for the earnings and dividend agenda.

Writes are upserts on the event key. Both a report date and an estimate move
before the event — a company reschedules, analysts revise — so a re-run must
correct the row rather than collide with it or stack a second one beside it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.equity_calendar.nasdaq import DividendEvent, EarningsEvent

_UPSERT_EARNINGS = text(
    """
    INSERT INTO market_data.equity_earnings_calendar
        (symbol, report_date, session, name, fiscal_quarter_ending, eps_forecast,
         estimate_count, last_year_eps, last_year_report_date, market_cap, ingested_at)
    VALUES
        (:symbol, :report_date, :session, :name, :fiscal_quarter_ending, :eps_forecast,
         :estimate_count, :last_year_eps, :last_year_report_date, :market_cap, :ingested_at)
    ON CONFLICT (symbol, report_date) DO UPDATE SET
        session = EXCLUDED.session,
        name = EXCLUDED.name,
        fiscal_quarter_ending = EXCLUDED.fiscal_quarter_ending,
        eps_forecast = EXCLUDED.eps_forecast,
        estimate_count = EXCLUDED.estimate_count,
        last_year_eps = EXCLUDED.last_year_eps,
        last_year_report_date = EXCLUDED.last_year_report_date,
        market_cap = EXCLUDED.market_cap,
        ingested_at = EXCLUDED.ingested_at
    """
)

_UPSERT_DIVIDEND = text(
    """
    INSERT INTO market_data.equity_dividend_calendar
        (symbol, ex_date, name, record_date, payment_date, announcement_date,
         dividend_rate, indicated_annual_dividend, ingested_at)
    VALUES
        (:symbol, :ex_date, :name, :record_date, :payment_date, :announcement_date,
         :dividend_rate, :indicated_annual_dividend, :ingested_at)
    ON CONFLICT (symbol, ex_date) DO UPDATE SET
        name = EXCLUDED.name,
        record_date = EXCLUDED.record_date,
        payment_date = EXCLUDED.payment_date,
        announcement_date = EXCLUDED.announcement_date,
        dividend_rate = EXCLUDED.dividend_rate,
        indicated_annual_dividend = EXCLUDED.indicated_annual_dividend,
        ingested_at = EXCLUDED.ingested_at
    """
)

#: The agenda joins what the platform already knows about each name: sector for
#: filtering, short interest for what is positioned into the print. LEFT joins
#: throughout — a company the screener has never heard of still reports.
_READ_EARNINGS = text(
    """
    SELECT e.symbol, e.report_date, e.session, e.name, e.fiscal_quarter_ending,
           e.eps_forecast, e.estimate_count, e.last_year_eps, e.last_year_report_date,
           e.market_cap, u.sector, u.industry,
           si.days_to_cover,
           (w.symbol IS NOT NULL) AS watched,
           r.quarters, r.beats, r.misses, r.in_line, r.avg_surprise_pct,
           r.median_abs_move_pct, r.beat_and_fell, r.direction_hits, r.measured_moves
    FROM market_data.equity_earnings_calendar e
    LEFT JOIN market_data.equity_universe u ON u.symbol = e.symbol
    LEFT JOIN LATERAL (
        SELECT days_to_cover
        FROM market_data.equity_short_interest s
        WHERE s.symbol = e.symbol
        ORDER BY s.settlement_date DESC
        LIMIT 1
    ) si ON TRUE
    LEFT JOIN LATERAL (
        SELECT symbol FROM market_data.watchlist_entries w2
        WHERE w2.symbol = e.symbol AND w2.exchange = ANY(:equity_exchanges)
        LIMIT 1
    ) w ON TRUE
    LEFT JOIN market_data.equity_earnings_reaction r ON r.symbol = e.symbol
    WHERE e.report_date BETWEEN :start AND :end
    ORDER BY e.report_date, e.market_cap DESC NULLS LAST, e.symbol
    """
)

_READ_DIVIDENDS = text(
    """
    SELECT d.symbol, d.ex_date, d.name, d.record_date, d.payment_date, d.announcement_date,
           d.dividend_rate, d.indicated_annual_dividend,
           u.sector, u.industry, u.last_sale,
           (w.symbol IS NOT NULL) AS watched
    FROM market_data.equity_dividend_calendar d
    LEFT JOIN market_data.equity_universe u ON u.symbol = d.symbol
    LEFT JOIN LATERAL (
        SELECT symbol FROM market_data.watchlist_entries w2
        WHERE w2.symbol = d.symbol AND w2.exchange = ANY(:equity_exchanges)
        LIMIT 1
    ) w ON TRUE
    WHERE d.ex_date BETWEEN :start AND :end
    ORDER BY d.ex_date, d.symbol
    """
)

_COVERAGE = text(
    """
    SELECT min(report_date) AS earliest, max(report_date) AS latest,
           count(*) AS events, max(ingested_at) AS refreshed_at
    FROM market_data.equity_earnings_calendar
    """
)


async def upsert_earnings(executor: AsyncExecutor, *, events: list[EarningsEvent], now: datetime) -> int:
    for event in events:
        await executor.execute(
            _UPSERT_EARNINGS,
            {
                "symbol": event.symbol,
                "report_date": event.report_date,
                "session": event.session,
                "name": event.name,
                "fiscal_quarter_ending": event.fiscal_quarter_ending,
                "eps_forecast": event.eps_forecast,
                "estimate_count": event.estimate_count,
                "last_year_eps": event.last_year_eps,
                "last_year_report_date": event.last_year_report_date,
                "market_cap": event.market_cap,
                "ingested_at": now,
            },
        )
    return len(events)


async def upsert_dividends(executor: AsyncExecutor, *, events: list[DividendEvent], now: datetime) -> int:
    for event in events:
        await executor.execute(
            _UPSERT_DIVIDEND,
            {
                "symbol": event.symbol,
                "ex_date": event.ex_date,
                "name": event.name,
                "record_date": event.record_date,
                "payment_date": event.payment_date,
                "announcement_date": event.announcement_date,
                "dividend_rate": event.dividend_rate,
                "indicated_annual_dividend": event.indicated_annual_dividend,
                "ingested_at": now,
            },
        )
    return len(events)


async def fetch_earnings(
    executor: AsyncExecutor, *, start: date, end: date, equity_exchanges: list[str]
) -> list[dict[str, Any]]:
    result = await executor.execute(_READ_EARNINGS, {"start": start, "end": end, "equity_exchanges": equity_exchanges})
    return [dict(row) for row in result.mappings().all()]


async def fetch_dividends(
    executor: AsyncExecutor, *, start: date, end: date, equity_exchanges: list[str]
) -> list[dict[str, Any]]:
    result = await executor.execute(_READ_DIVIDENDS, {"start": start, "end": end, "equity_exchanges": equity_exchanges})
    return [dict(row) for row in result.mappings().all()]


async def coverage(executor: AsyncExecutor) -> dict[str, Any]:
    result = await executor.execute(_COVERAGE)
    row = result.mappings().first()
    return dict(row) if row is not None else {}


# --- reported quarters and their measured reactions --------------------------

_UPSERT_HISTORY = text(
    """
    INSERT INTO market_data.equity_earnings_history
        (symbol, report_date, fiscal_quarter_end, actual_eps, consensus_eps, surprise_pct,
         move_session_pct, move_span_pct, ingested_at)
    VALUES
        (:symbol, :report_date, :fiscal_quarter_end, :actual_eps, :consensus_eps, :surprise_pct,
         :move_session_pct, :move_span_pct, :ingested_at)
    ON CONFLICT (symbol, report_date) DO UPDATE SET
        fiscal_quarter_end = EXCLUDED.fiscal_quarter_end,
        actual_eps = EXCLUDED.actual_eps,
        consensus_eps = EXCLUDED.consensus_eps,
        surprise_pct = EXCLUDED.surprise_pct,
        -- Moves are recomputed from bars that themselves get corrected by
        -- corporate actions, so a re-run must overwrite rather than keep the
        -- first answer.
        move_session_pct = EXCLUDED.move_session_pct,
        move_span_pct = EXCLUDED.move_span_pct,
        ingested_at = EXCLUDED.ingested_at
    """
)

_UPSERT_REACTION = text(
    """
    INSERT INTO market_data.equity_earnings_reaction
        (symbol, quarters, beats, misses, in_line, avg_surprise_pct, median_abs_move_pct,
         beat_and_fell, direction_hits, measured_moves, last_report_date, computed_at)
    VALUES
        (:symbol, :quarters, :beats, :misses, :in_line, :avg_surprise_pct, :median_abs_move_pct,
         :beat_and_fell, :direction_hits, :measured_moves, :last_report_date, :computed_at)
    ON CONFLICT (symbol) DO UPDATE SET
        quarters = EXCLUDED.quarters,
        beats = EXCLUDED.beats,
        misses = EXCLUDED.misses,
        in_line = EXCLUDED.in_line,
        avg_surprise_pct = EXCLUDED.avg_surprise_pct,
        median_abs_move_pct = EXCLUDED.median_abs_move_pct,
        beat_and_fell = EXCLUDED.beat_and_fell,
        direction_hits = EXCLUDED.direction_hits,
        measured_moves = EXCLUDED.measured_moves,
        last_report_date = EXCLUDED.last_report_date,
        computed_at = EXCLUDED.computed_at
    """
)

#: The move around one report date, measured on the SPLIT basis: a dividend gap
#: is a move the holder actually experienced, while a split is arithmetic that
#: would fabricate one. Same choice the squeeze lane makes, for the same reason.
_REPORT_MOVE = text(
    """
    WITH series AS (
        SELECT trade_date, close,
               lag(close) OVER (ORDER BY trade_date) AS prev_close,
               lead(close) OVER (ORDER BY trade_date) AS next_close
        FROM market_data.equity_daily_adjusted
        WHERE symbol = :symbol AND adjustment = 'split'
    )
    SELECT prev_close, close, next_close
    FROM series
    WHERE trade_date = (SELECT min(trade_date) FROM series WHERE trade_date >= :report_date)
    """
)

_READ_HISTORY = text(
    """
    SELECT symbol, report_date, fiscal_quarter_end, actual_eps, consensus_eps,
           surprise_pct, move_session_pct, move_span_pct
    FROM market_data.equity_earnings_history
    WHERE symbol = :symbol
    ORDER BY report_date DESC
    """
)


async def upsert_history(executor: AsyncExecutor, *, results: list[Any], now: datetime) -> int:
    for result in results:
        await executor.execute(
            _UPSERT_HISTORY,
            {
                "symbol": result.symbol,
                "report_date": result.report_date,
                "fiscal_quarter_end": result.fiscal_quarter_end,
                "actual_eps": result.actual_eps,
                "consensus_eps": result.consensus_eps,
                "surprise_pct": result.surprise_pct,
                "move_session_pct": result.move_session_pct,
                "move_span_pct": result.move_span_pct,
                "ingested_at": now,
            },
        )
    return len(results)


async def upsert_reaction(executor: AsyncExecutor, *, summary: Any, now: datetime) -> None:
    await executor.execute(
        _UPSERT_REACTION,
        {
            "symbol": summary.symbol,
            "quarters": summary.quarters,
            "beats": summary.beats,
            "misses": summary.misses,
            "in_line": summary.in_line,
            "avg_surprise_pct": summary.avg_surprise_pct,
            "median_abs_move_pct": summary.median_abs_move_pct,
            "beat_and_fell": summary.beat_and_fell,
            "direction_hits": summary.direction_hits,
            "measured_moves": summary.measured_moves,
            "last_report_date": summary.last_report_date,
            "computed_at": now,
        },
    )


async def report_move(executor: AsyncExecutor, *, symbol: str, report_date: date) -> dict[str, Any] | None:
    """Closes around a report date, or None when the series does not reach it."""
    result = await executor.execute(_REPORT_MOVE, {"symbol": symbol, "report_date": report_date})
    row = result.mappings().first()
    return dict(row) if row is not None else None


async def fetch_history(executor: AsyncExecutor, *, symbol: str) -> list[dict[str, Any]]:
    result = await executor.execute(_READ_HISTORY, {"symbol": symbol})
    return [dict(row) for row in result.mappings().all()]


_UPCOMING_SYMBOLS = text(
    """
    SELECT symbol
    FROM market_data.equity_earnings_calendar
    WHERE report_date BETWEEN :start AND :end
    ORDER BY report_date, market_cap DESC NULLS LAST
    LIMIT :limit
    """
)


async def upcoming_symbols(executor: AsyncExecutor, *, start: date, end: date, limit: int) -> list[str]:
    """Companies with a report ahead of them, soonest first, largest first
    within a day — so a truncated pass still covers what a reader will see."""
    result = await executor.execute(_UPCOMING_SYMBOLS, {"start": start, "end": end, "limit": limit})
    return [str(row[0]) for row in result.fetchall()]
