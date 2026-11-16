"""Storage for SEC company facts and the ticker-to-CIK map."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.us_fundamentals.sec import Fact

_UPSERT_TICKERS = text(
    """
    INSERT INTO market_data.sec_tickers (symbol, cik, title, updated_at)
    VALUES (:symbol, :cik, :title, :now)
    ON CONFLICT (symbol) DO UPDATE SET
        cik = EXCLUDED.cik,
        title = COALESCE(EXCLUDED.title, market_data.sec_tickers.title),
        updated_at = EXCLUDED.updated_at
    """
)

#: The uniqueness is expressed over COALESCE(period_start, ...) because an
#: instant has no start, and ON CONFLICT has to name the same expression the
#: index was built on or Postgres cannot infer it.
_UPSERT_FACTS = text(
    """
    INSERT INTO market_data.us_fundamentals
        (cik, taxonomy, tag, unit, period_start, period_end, fy, fp, form, filed, accn, val, ingested_at)
    VALUES
        (:cik, :taxonomy, :tag, :unit, :period_start, :period_end, :fy, :fp, :form, :filed, :accn, :val, :now)
    ON CONFLICT (cik, taxonomy, tag, unit, COALESCE(period_start, '0001-01-01'::date), period_end, accn)
    DO UPDATE SET
        val = EXCLUDED.val,
        fy = EXCLUDED.fy,
        fp = EXCLUDED.fp,
        form = EXCLUDED.form,
        filed = EXCLUDED.filed,
        ingested_at = EXCLUDED.ingested_at
    """
)

#: Symbols the screener covers: in the tracked universe AND mapped to a CIK.
#: The join is what keeps the fact walk to 3,800 companies instead of SEC's
#: 10,400 registered tickers, most of which have no price series here.
_COVERED_SYMBOLS = text(
    """
    SELECT t.symbol, t.cik
    FROM market_data.sec_tickers t
    JOIN market_data.equity_universe u ON u.symbol = t.symbol
    WHERE NOT u.is_etf
    ORDER BY u.market_cap DESC NULLS LAST, t.symbol
    """
)

_STORED_CIKS = text("SELECT DISTINCT cik FROM market_data.us_fundamentals")

_SUMMARY = text(
    """
    SELECT
        count(DISTINCT cik) AS companies,
        count(*) AS facts,
        min(period_end) AS first_period,
        max(period_end) AS last_period,
        max(filed) AS last_filed
    FROM market_data.us_fundamentals
    """
)

#: One company's facts as they were public on a date. The DISTINCT ON keeps the
#: newest filing per (tag, period) among those already filed — which is exactly
#: what a decision made on that date could have read, restatements included only
#: if they had landed.
_FACTS_AS_OF = text(
    """
    SELECT DISTINCT ON (tag, unit, COALESCE(period_start, '0001-01-01'::date), period_end)
        tag, unit, period_start, period_end, fy, fp, form, filed, accn, val
    FROM market_data.us_fundamentals
    WHERE cik = :cik
      AND (:as_of IS NULL OR filed <= :as_of)
      AND (:tags IS NULL OR tag = ANY(:tags))
    ORDER BY tag, unit, COALESCE(period_start, '0001-01-01'::date), period_end, filed DESC, accn DESC
    """
)


async def upsert_ticker_map(executor: AsyncExecutor, mapping: dict[str, int], *, now: datetime) -> int:
    if not mapping:
        return 0
    rows = [{"symbol": symbol, "cik": cik, "title": None, "now": now} for symbol, cik in mapping.items()]
    await executor.execute(_UPSERT_TICKERS, rows)
    return len(rows)


async def upsert_facts(executor: AsyncExecutor, facts: list[Fact], *, now: datetime) -> int:
    if not facts:
        return 0
    rows = [
        {
            "cik": fact.cik,
            "taxonomy": fact.taxonomy,
            "tag": fact.tag,
            "unit": fact.unit,
            "period_start": fact.period_start,
            "period_end": fact.period_end,
            "fy": fact.fy,
            "fp": fact.fp,
            "form": fact.form,
            "filed": fact.filed,
            "accn": fact.accn,
            "val": fact.val,
            "now": now,
        }
        for fact in facts
    ]
    await executor.execute(_UPSERT_FACTS, rows)
    return len(rows)


async def covered_symbols(executor: AsyncExecutor) -> list[tuple[str, int]]:
    result = await executor.execute(_COVERED_SYMBOLS)
    return [(row[0], row[1]) for row in result.fetchall()]


async def stored_ciks(executor: AsyncExecutor) -> set[int]:
    result = await executor.execute(_STORED_CIKS)
    return {row[0] for row in result.fetchall()}


async def summary(executor: AsyncExecutor) -> dict[str, Any]:
    row = (await executor.execute(_SUMMARY)).fetchone()
    if row is None:
        return {"companies": 0, "facts": 0, "first_period": None, "last_period": None, "last_filed": None}
    return dict(row._mapping)


async def facts_as_of(
    executor: AsyncExecutor,
    *,
    cik: int,
    as_of: date | None = None,
    tags: list[str] | None = None,
) -> list[dict[str, Any]]:
    result = await executor.execute(_FACTS_AS_OF, {"cik": cik, "as_of": as_of, "tags": tags})
    return [dict(row._mapping) for row in result.fetchall()]
