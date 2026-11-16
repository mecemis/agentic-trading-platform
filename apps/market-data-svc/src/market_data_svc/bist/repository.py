"""SQL for the BIST lane. Every statement lives here, none anywhere else."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.bist.client import BistCompany
from market_data_svc.bist.financials import FinancialLine
from market_data_svc.bist.sectors import SectorAssignment
from market_data_svc.candle_query import AsyncExecutor

_UPSERT_INSTRUMENT = text(
    """
    INSERT INTO market_data.bist_instruments
        (ticker, unvan, sehir, uye_tipi, islem_goruyor, first_seen_on, last_seen_on, ingested_at)
    VALUES (:ticker, :unvan, :sehir, :uye_tipi, FALSE, :today, :today, :now)
    ON CONFLICT (ticker) DO UPDATE SET
        unvan = COALESCE(EXCLUDED.unvan, market_data.bist_instruments.unvan),
        sehir = COALESCE(EXCLUDED.sehir, market_data.bist_instruments.sehir),
        uye_tipi = COALESCE(EXCLUDED.uye_tipi, market_data.bist_instruments.uye_tipi),
        last_seen_on = EXCLUDED.last_seen_on,
        ingested_at = EXCLUDED.ingested_at
    """
)

#: Whether the price source answers for a ticker, decided by the source rather
#: than by the ticker's shape. Set separately from the identity upsert so a KAP
#: refresh never silently un-marks a line that trades.
_MARK_TRADED = text(
    """
    UPDATE market_data.bist_instruments
    SET islem_goruyor = :traded, ingested_at = :now
    WHERE ticker = :ticker AND islem_goruyor IS DISTINCT FROM :traded
    """
)

#: Closes come from the history endpoint, which only ever holds finished
#: sessions. COALESCE on the enrichment columns so a later, richer write is
#: never undone by an earlier close-only one replaying.
_UPSERT_CLOSE = text(
    """
    INSERT INTO market_data.bist_daily (ticker, tarih, kapanis, ingested_at)
    VALUES (:ticker, :tarih, :kapanis, :now)
    ON CONFLICT (ticker, tarih) DO UPDATE SET
        kapanis = EXCLUDED.kapanis,
        ingested_at = EXCLUDED.ingested_at
    """
)

_ENRICH_SESSION = text(
    """
    UPDATE market_data.bist_daily
    SET acilis = COALESCE(:acilis, acilis),
        yuksek = COALESCE(:yuksek, yuksek),
        dusuk = COALESCE(:dusuk, dusuk),
        hacim = COALESCE(:hacim, hacim),
        islem_adedi = COALESCE(:islem_adedi, islem_adedi),
        piyasa_degeri = COALESCE(:piyasa_degeri, piyasa_degeri),
        fiili_dolasim = COALESCE(:fiili_dolasim, fiili_dolasim),
        ingested_at = :now
    WHERE ticker = :ticker AND tarih = :tarih
    """
)

#: Size, as of the moment the quote behind it was read. Kept on the instrument
#: rather than the session because it is price times shares outstanding, not a
#: fact about a trading day — and because the session-scoped version was null on
#: every row during trading hours, which left the board ranking arbitrarily.
_UPDATE_SIZE = text(
    """
    UPDATE market_data.bist_instruments
    SET piyasa_degeri = COALESCE(:piyasa_degeri, piyasa_degeri),
        fiili_dolasim = COALESCE(:fiili_dolasim, fiili_dolasim),
        olculdu = :olculdu
    WHERE ticker = :ticker
    """
)

_COVERAGE = text(
    """
    SELECT
        (SELECT count(*) FROM market_data.bist_instruments) AS sirketler,
        (SELECT count(*) FROM market_data.bist_instruments WHERE islem_goruyor) AS islem_goren,
        (SELECT count(*) FROM market_data.bist_daily) AS satirlar,
        (SELECT min(tarih) FROM market_data.bist_daily) AS ilk,
        (SELECT max(tarih) FROM market_data.bist_daily) AS son,
        (SELECT count(DISTINCT tarih) FROM market_data.bist_daily) AS seanslar
    """
)

#: Where each ticker's stored history ends, so a refresh asks only for what is
#: missing. 800 tickers times five years is the difference between a cycle that
#: finishes and one that never does.
_LAST_SESSIONS = text(
    """
    SELECT ticker, max(tarih) AS son
    FROM market_data.bist_daily
    GROUP BY ticker
    """
)

_TRADED_TICKERS = text(
    """
    SELECT ticker FROM market_data.bist_instruments
    WHERE :include_untested IS TRUE OR islem_goruyor IS TRUE
    ORDER BY ticker
    """
)

#: The board: every traded line with its latest two sessions, so the daily move
#: is derived here rather than assumed by the caller. `fiyat > 0` throughout —
#: the fund lane learned what happens when a zero is read as a price.
_BOARD = text(
    """
    SELECT
        i.ticker, i.unvan, i.sehir,
        -- Size from the instrument, which always has it; the session's own
        -- copy is only ever written when the quote genuinely described that
        -- session, which during trading hours it does not.
        i.piyasa_degeri, i.fiili_dolasim, i.olculdu,
        d.tarih AS son_seans, d.onceki_tarih AS onceki_seans,
        d.kapanis, d.acilis, d.yuksek, d.dusuk, d.hacim, d.islem_adedi,
        d.gunluk_getiri_pct
    FROM market_data.bist_instruments i
    JOIN LATERAL (
        SELECT
            tarih, kapanis, acilis, yuksek, dusuk, hacim, islem_adedi,
            piyasa_degeri, fiili_dolasim, onceki_tarih,
            CASE WHEN onceki_kapanis > 0 THEN (kapanis / onceki_kapanis - 1) * 100 END AS gunluk_getiri_pct
        FROM (
            SELECT
                tarih, kapanis, acilis, yuksek, dusuk, hacim, islem_adedi,
                lead(tarih) OVER (ORDER BY tarih DESC) AS onceki_tarih,
                lead(kapanis) OVER (ORDER BY tarih DESC) AS onceki_kapanis,
                row_number() OVER (ORDER BY tarih DESC) AS rn
            FROM market_data.bist_daily
            WHERE ticker = i.ticker AND kapanis > 0
            ORDER BY tarih DESC
            LIMIT 2
        ) w
        WHERE rn = 1
    ) d ON TRUE
    WHERE i.islem_goruyor IS TRUE
    ORDER BY i.piyasa_degeri DESC NULLS LAST
    LIMIT :limit
    """
)

_SERIES = text(
    """
    SELECT tarih, kapanis, acilis, yuksek, dusuk, hacim, piyasa_degeri
    FROM market_data.bist_daily
    WHERE ticker = :ticker AND tarih >= :since AND kapanis > 0
    ORDER BY tarih
    """
)

_INSTRUMENT = text(
    """
    SELECT ticker, unvan, sehir, uye_tipi, islem_goruyor, first_seen_on, last_seen_on
    FROM market_data.bist_instruments
    WHERE ticker = :ticker
    """
)


async def upsert_companies(executor: AsyncExecutor, companies: list[BistCompany], *, today: date, now: datetime) -> int:
    if not companies:
        return 0
    rows = [
        {
            "ticker": c.ticker,
            "unvan": c.unvan,
            "sehir": c.sehir,
            "uye_tipi": c.uye_tipi,
            "today": today,
            "now": now,
        }
        for c in companies
    ]
    await executor.execute(_UPSERT_INSTRUMENT, rows)
    return len(rows)


async def mark_traded(executor: AsyncExecutor, *, ticker: str, traded: bool, now: datetime) -> None:
    await executor.execute(_MARK_TRADED, {"ticker": ticker, "traded": traded, "now": now})


async def upsert_closes(
    executor: AsyncExecutor, *, ticker: str, closes: list[tuple[date, float]], now: datetime
) -> int:
    if not closes:
        return 0
    rows = [{"ticker": ticker, "tarih": d, "kapanis": c, "now": now} for d, c in closes]
    await executor.execute(_UPSERT_CLOSE, rows)
    return len(rows)


async def enrich_session(executor: AsyncExecutor, params: dict[str, Any]) -> int:
    result = await executor.execute(_ENRICH_SESSION, params)
    return int(result.rowcount or 0)


async def update_size(executor: AsyncExecutor, params: dict[str, Any]) -> None:
    """Record the company's current size. Unconditional: unlike open/high/low,
    this is not a claim about which session it belongs to."""
    await executor.execute(_UPDATE_SIZE, params)


async def coverage(executor: AsyncExecutor) -> dict[str, Any]:
    result = await executor.execute(_COVERAGE)
    row = result.fetchone()
    return dict(row._mapping) if row is not None else {}


async def last_sessions(executor: AsyncExecutor) -> dict[str, date]:
    result = await executor.execute(_LAST_SESSIONS)
    return {row[0]: row[1] for row in result.fetchall()}


async def traded_tickers(executor: AsyncExecutor, *, include_untested: bool = False) -> list[str]:
    result = await executor.execute(_TRADED_TICKERS, {"include_untested": include_untested})
    return [row[0] for row in result.fetchall()]


async def fetch_board(executor: AsyncExecutor, *, limit: int = 1000) -> list[dict[str, Any]]:
    result = await executor.execute(_BOARD, {"limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_series(executor: AsyncExecutor, *, ticker: str, since: date) -> list[dict[str, Any]]:
    result = await executor.execute(_SERIES, {"ticker": ticker, "since": since})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_instrument(executor: AsyncExecutor, *, ticker: str) -> dict[str, Any] | None:
    result = await executor.execute(_INSTRUMENT, {"ticker": ticker})
    row = result.fetchone()
    return dict(row._mapping) if row is not None else None


# --- Intraday quote samples (hourly volume + the occasional real wick) -------

_INSERT_SAMPLE = text(
    """
    INSERT INTO market_data.bist_quote_samples
        (ticker, alindi, kumulatif_hacim, gun_yuksek, gun_dusuk, son_fiyat, ingested_at)
    VALUES (:ticker, :alindi, :kumulatif_hacim, :gun_yuksek, :gun_dusuk, :son_fiyat, :now)
    ON CONFLICT (ticker, alindi) DO NOTHING
    """
)

#: Samples for one ticker over the days an hourly refresh just touched. Bounded
#: by date rather than count: the pairing only means anything between readings
#: taken about an hour apart, and a LIMIT would silently cross sessions.
_SAMPLES_SINCE = text(
    """
    SELECT alindi, kumulatif_hacim, gun_yuksek, gun_dusuk
    FROM market_data.bist_quote_samples
    WHERE ticker = :ticker AND alindi >= :since
    ORDER BY alindi
    """
)

#: Samples older than this are dropped: they have already been folded into the
#: candles they describe, and keeping every reading forever would grow a table
#: with no reader.
_PRUNE_SAMPLES = text("DELETE FROM market_data.bist_quote_samples WHERE alindi < :before")


async def insert_quote_sample(executor: AsyncExecutor, params: dict[str, Any]) -> None:
    await executor.execute(_INSERT_SAMPLE, params)


async def fetch_samples_since(executor: AsyncExecutor, *, ticker: str, since: datetime) -> list[dict[str, Any]]:
    result = await executor.execute(_SAMPLES_SINCE, {"ticker": ticker, "since": since})
    return [dict(row._mapping) for row in result.fetchall()]


async def prune_quote_samples(executor: AsyncExecutor, *, before: datetime) -> int:
    result = await executor.execute(_PRUNE_SAMPLES, {"before": before})
    return int(result.rowcount or 0)


_UPSERT_FINANCIALS = text(
    """
    INSERT INTO market_data.bist_financials
        (ticker, yil, donem_ay, grup, kalem_kodu, kalem_adi, kalem_adi_en, deger, donem, ingested_at)
    VALUES
        (:ticker, :yil, :donem_ay, :grup, :kalem_kodu, :kalem_adi, :kalem_adi_en, :deger, :donem, :now)
    ON CONFLICT (ticker, yil, donem_ay, grup, kalem_kodu) DO UPDATE SET
        kalem_adi = COALESCE(EXCLUDED.kalem_adi, market_data.bist_financials.kalem_adi),
        kalem_adi_en = COALESCE(EXCLUDED.kalem_adi_en, market_data.bist_financials.kalem_adi_en),
        deger = EXCLUDED.deger,
        ingested_at = EXCLUDED.ingested_at
    """
)

#: Statements are restated. An overwrite is therefore correct and a DO NOTHING
#: would freeze exactly the rows a re-read exists to fix — the same reasoning as
#: the adjusted-bar store, for the same reason: the source's history is mutable.

_SET_SECTOR = text(
    """
    UPDATE market_data.bist_instruments
       SET sektor = :sektor, sektor_kodu = :sektor_kodu
     WHERE ticker = :ticker
    """
)

_SET_FINANCIAL_GROUP = text(
    """
    UPDATE market_data.bist_instruments
       SET mali_grup = :grup, mali_grup_denendi = :now
     WHERE ticker = :ticker
    """
)

#: Tickers that trade and still need their statement group established. The
#: NULL check is on the PROBE timestamp, not on the group: a company that was
#: probed and answered nothing has a NULL group forever, and re-probing it every
#: cycle would cost three requests a head for no new information.
_UNPROBED_TICKERS = text(
    """
    SELECT ticker
    FROM market_data.bist_instruments
    WHERE islem_goruyor AND mali_grup_denendi IS NULL
    ORDER BY piyasa_degeri DESC NULLS LAST, ticker
    """
)

_FINANCIAL_TICKERS = text(
    """
    SELECT ticker, mali_grup
    FROM market_data.bist_instruments
    WHERE islem_goruyor AND mali_grup IS NOT NULL
    ORDER BY piyasa_degeri DESC NULLS LAST, ticker
    """
)

#: Which company-years are already stored, so a walk resumes instead of
#: restarting. A year is "covered" when any line item exists for its December
#: period — the endpoint returns the whole statement or nothing, so one row is
#: as good a witness as all of them.
_FINANCIAL_COVERAGE = text(
    """
    SELECT ticker, yil, count(*) AS satir
    FROM market_data.bist_financials
    GROUP BY ticker, yil
    """
)

_FINANCIAL_SUMMARY = text(
    """
    SELECT
        count(DISTINCT ticker) AS sirket,
        count(*) AS satir,
        min(donem) AS ilk_donem,
        max(donem) AS son_donem
    FROM market_data.bist_financials
    """
)

_STATEMENT = text(
    """
    SELECT yil, donem_ay, grup, kalem_kodu, kalem_adi, kalem_adi_en, deger, donem
    FROM market_data.bist_financials
    WHERE ticker = :ticker
      AND (:kalemler IS NULL OR kalem_kodu = ANY(:kalemler))
    ORDER BY donem DESC, kalem_kodu
    """
)


async def upsert_financials(executor: AsyncExecutor, lines: list[FinancialLine], *, now: datetime) -> int:
    """Store statement lines exactly as the source reported them."""
    if not lines:
        return 0
    rows = [
        {
            "ticker": line.ticker,
            "yil": line.yil,
            "donem_ay": line.donem_ay,
            "grup": line.grup,
            "kalem_kodu": line.kalem_kodu,
            "kalem_adi": line.kalem_adi,
            "kalem_adi_en": line.kalem_adi_en,
            "deger": line.deger,
            "donem": line.donem,
            "now": now,
        }
        for line in lines
    ]
    await executor.execute(_UPSERT_FINANCIALS, rows)
    return len(rows)


async def set_sectors(executor: AsyncExecutor, assignments: list[SectorAssignment]) -> int:
    """Attach KAP sectors to the instruments we already know about.

    An UPDATE rather than an upsert: KAP's sector page lists companies this lane
    may never have seen (unlisted, or a code that does not trade), and inventing
    instrument rows from it would put lines on the board that have no price.
    """
    if not assignments:
        return 0
    rows = [{"ticker": a.ticker, "sektor": a.sektor, "sektor_kodu": a.sektor_kodu} for a in assignments]
    await executor.execute(_SET_SECTOR, rows)
    return len(rows)


async def set_financial_group(executor: AsyncExecutor, *, ticker: str, grup: str | None, now: datetime) -> None:
    await executor.execute(_SET_FINANCIAL_GROUP, {"ticker": ticker, "grup": grup, "now": now})


async def unprobed_tickers(executor: AsyncExecutor) -> list[str]:
    result = await executor.execute(_UNPROBED_TICKERS)
    return [row[0] for row in result.fetchall()]


async def financial_tickers(executor: AsyncExecutor) -> list[tuple[str, str]]:
    result = await executor.execute(_FINANCIAL_TICKERS)
    return [(row[0], row[1]) for row in result.fetchall()]


async def financial_coverage(executor: AsyncExecutor) -> dict[tuple[str, int], int]:
    result = await executor.execute(_FINANCIAL_COVERAGE)
    return {(row[0], row[1]): row[2] for row in result.fetchall()}


async def financial_summary(executor: AsyncExecutor) -> dict[str, Any]:
    row = (await executor.execute(_FINANCIAL_SUMMARY)).fetchone()
    if row is None:
        return {"sirket": 0, "satir": 0, "ilk_donem": None, "son_donem": None}
    return dict(row._mapping)


async def fetch_statement(
    executor: AsyncExecutor, *, ticker: str, kalemler: list[str] | None = None
) -> list[dict[str, Any]]:
    result = await executor.execute(_STATEMENT, {"ticker": ticker, "kalemler": kalemler})
    return [dict(row._mapping) for row in result.fetchall()]
