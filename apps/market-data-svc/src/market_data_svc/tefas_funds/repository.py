"""All SQL for the fund lane. Nothing here decides anything.

Every write is an upsert on the natural key. A backfill month and the daily
cycle overlap by design — re-running yesterday must correct it, not collide —
and TEFAS does revise a published NAV, so ON CONFLICT DO NOTHING would freeze
exactly the rows that changed.

``fund_instruments`` is the one table written from two feeds with different
coverage: the daily feed sees every investment fund, the returns feed only the
TEFAS-traded ones. The upserts below are therefore deliberately partial —
neither feed is allowed to blank a column the other one owns.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.tefas_funds.client import BenchmarkRow, FundDailyRow, FundReturnRow

#: A zero price is NOT a price. TEFAS publishes a placeholder row — price,
#: unit count and size all zero — for a fund that has not priced yet on a
#: session it has otherwise published; 62 funds carried one on 2026-09-03. Read
#: as a price it is catastrophic rather than merely wrong: it values a holding
#: at a TOTAL LOSS, prints a -100% day, and looks to the split detector exactly
#: like a reverse split. So every read below that treats fund_daily as a price
#: source filters `fiyat > 0`. The rows stay stored, because TEFAS did publish
#: them and the coverage counts should say so.
_UPSERT_DAILY = text(
    """
    INSERT INTO market_data.fund_daily
        (fon_kodu, tarih, fiyat, pay_adedi, yatirimci_sayisi, portfoy_buyukluk, ingested_at)
    VALUES
        (:fon_kodu, :tarih, :fiyat, :pay_adedi, :yatirimci_sayisi, :portfoy_buyukluk, :ingested_at)
    ON CONFLICT (fon_kodu, tarih) DO UPDATE SET
        fiyat = EXCLUDED.fiyat,
        pay_adedi = EXCLUDED.pay_adedi,
        yatirimci_sayisi = EXCLUDED.yatirimci_sayisi,
        portfoy_buyukluk = EXCLUDED.portfoy_buyukluk,
        ingested_at = EXCLUDED.ingested_at
    """
)

#: Seen by the daily feed: identity and the dates it traded between. Category,
#: risk and TEFAS status are left alone — this feed does not carry them, and
#: COALESCE keeps a fund that drops out of the returns feed for a day from
#: losing what the other feed established.
_UPSERT_INSTRUMENT_FROM_DAILY = text(
    """
    INSERT INTO market_data.fund_instruments
        (fon_kodu, fon_unvan, first_seen_on, last_seen_on, updated_at)
    VALUES
        (:fon_kodu, :fon_unvan, :first_on, :last_on, :updated_at)
    ON CONFLICT (fon_kodu) DO UPDATE SET
        fon_unvan = COALESCE(EXCLUDED.fon_unvan, market_data.fund_instruments.fon_unvan),
        first_seen_on = LEAST(market_data.fund_instruments.first_seen_on, EXCLUDED.first_seen_on),
        last_seen_on = GREATEST(market_data.fund_instruments.last_seen_on, EXCLUDED.last_seen_on),
        updated_at = EXCLUDED.updated_at
    """
)

#: Seen by the returns feed: the classification columns. Dates are not touched
#: — this feed reports no session, so writing today into last_seen_on would
#: claim the fund traded today on evidence that does not say so.
_UPSERT_INSTRUMENT_FROM_RETURNS = text(
    """
    INSERT INTO market_data.fund_instruments
        (fon_kodu, fon_unvan, kategori, risk_degeri, tefas_durum,
         first_seen_on, last_seen_on, updated_at)
    VALUES
        (:fon_kodu, :fon_unvan, :kategori, :risk_degeri, :tefas_durum,
         :as_of, :as_of, :updated_at)
    ON CONFLICT (fon_kodu) DO UPDATE SET
        fon_unvan = COALESCE(EXCLUDED.fon_unvan, market_data.fund_instruments.fon_unvan),
        kategori = COALESCE(EXCLUDED.kategori, market_data.fund_instruments.kategori),
        risk_degeri = COALESCE(EXCLUDED.risk_degeri, market_data.fund_instruments.risk_degeri),
        tefas_durum = EXCLUDED.tefas_durum,
        updated_at = EXCLUDED.updated_at
    """
)

_UPSERT_FOUNDER = text(
    """
    UPDATE market_data.fund_instruments
    SET kurucu_kodu = :kurucu_kodu, kurucu_unvan = :kurucu_unvan, updated_at = :updated_at
    WHERE fon_kodu = :fon_kodu
    """
)

_UPSERT_RETURNS = text(
    """
    INSERT INTO market_data.fund_period_returns
        (fon_kodu, as_of, getiri_1a, getiri_3a, getiri_6a, getiri_1y, getiri_ytd,
         getiri_3y, getiri_5y, risk_degeri, kategori, tefas_durum, ingested_at)
    VALUES
        (:fon_kodu, :as_of, :getiri_1a, :getiri_3a, :getiri_6a, :getiri_1y, :getiri_ytd,
         :getiri_3y, :getiri_5y, :risk_degeri, :kategori, :tefas_durum, :ingested_at)
    ON CONFLICT (fon_kodu, as_of) DO UPDATE SET
        getiri_1a = EXCLUDED.getiri_1a,
        getiri_3a = EXCLUDED.getiri_3a,
        getiri_6a = EXCLUDED.getiri_6a,
        getiri_1y = EXCLUDED.getiri_1y,
        getiri_ytd = EXCLUDED.getiri_ytd,
        getiri_3y = EXCLUDED.getiri_3y,
        getiri_5y = EXCLUDED.getiri_5y,
        risk_degeri = EXCLUDED.risk_degeri,
        kategori = EXCLUDED.kategori,
        tefas_durum = EXCLUDED.tefas_durum,
        ingested_at = EXCLUDED.ingested_at
    """
)

_UPSERT_BENCHMARK = text(
    """
    INSERT INTO market_data.fund_benchmarks (as_of, periyod, benchmark_kod, getiri, ingested_at)
    VALUES (:as_of, :periyod, :benchmark_kod, :getiri, :ingested_at)
    ON CONFLICT (as_of, periyod, benchmark_kod) DO UPDATE SET
        getiri = EXCLUDED.getiri,
        ingested_at = EXCLUDED.ingested_at
    """
)

_COVERAGE = text(
    """
    SELECT
        (SELECT count(*) FROM market_data.fund_instruments) AS funds,
        (SELECT count(*) FROM market_data.fund_daily) AS rows,
        (SELECT min(tarih) FROM market_data.fund_daily) AS oldest,
        (SELECT max(tarih) FROM market_data.fund_daily) AS newest,
        (SELECT count(DISTINCT tarih) FROM market_data.fund_daily) AS sessions,
        (SELECT max(as_of) FROM market_data.fund_period_returns) AS returns_as_of,
        (SELECT max(as_of) FROM market_data.fund_benchmarks) AS benchmarks_as_of
    """
)

#: Months already stored, with how many sessions each holds. The backfill uses
#: this to skip work: re-fetching a settled month costs 27 seconds and 10 MB and
#: cannot change, but a month still in progress must be re-fetched.
_STORED_MONTHS = text(
    """
    SELECT date_trunc('month', tarih)::date AS month, count(DISTINCT tarih) AS sessions
    FROM market_data.fund_daily
    GROUP BY 1
    ORDER BY 1
    """
)

_UNIVERSE = text(
    """
    SELECT i.fon_kodu, i.fon_unvan, i.kategori, i.kurucu_kodu, i.kurucu_unvan,
           i.risk_degeri, i.tefas_durum, i.first_seen_on, i.last_seen_on,
           d.tarih, d.fiyat, d.pay_adedi, d.yatirimci_sayisi, d.portfoy_buyukluk
    FROM market_data.fund_instruments i
    LEFT JOIN LATERAL (
        SELECT tarih, fiyat, pay_adedi, yatirimci_sayisi, portfoy_buyukluk
        FROM market_data.fund_daily
        WHERE fon_kodu = i.fon_kodu AND fiyat > 0
        ORDER BY tarih DESC
        LIMIT 1
    ) d ON TRUE
    -- CAST rather than `:param::type`: asyncpg cannot infer an untyped NULL
    -- parameter, and SQLAlchemy reads the `::` shorthand as part of the name.
    WHERE (CAST(:kategori AS TEXT) IS NULL OR i.kategori = CAST(:kategori AS TEXT))
      AND (CAST(:tefas_only AS BOOLEAN) IS NOT TRUE OR i.tefas_durum IS TRUE)
    ORDER BY d.portfoy_buyukluk DESC NULLS LAST
    LIMIT :limit
    """
)

_LATEST_BENCHMARKS = text(
    """
    SELECT benchmark_kod, periyod, getiri, as_of
    FROM market_data.fund_benchmarks
    WHERE as_of = (SELECT max(as_of) FROM market_data.fund_benchmarks)
    ORDER BY periyod, benchmark_kod
    """
)


async def upsert_daily(executor: AsyncExecutor, rows: list[FundDailyRow], *, now: datetime) -> int:
    """Store sessions and let each one advance the instrument's seen-window."""
    if not rows:
        return 0
    await executor.execute(
        _UPSERT_DAILY,
        [
            {
                "fon_kodu": r.fon_kodu,
                "tarih": r.tarih,
                "fiyat": r.fiyat,
                "pay_adedi": r.pay_adedi,
                "yatirimci_sayisi": r.yatirimci_sayisi,
                "portfoy_buyukluk": r.portfoy_buyukluk,
                "ingested_at": now,
            }
            for r in rows
        ],
    )
    # One row per fund carrying that fund's OWN first and last session in this
    # batch — not the batch's range, which would date every fund to the month's
    # edges whether or not it traded then.
    seen: dict[str, dict[str, Any]] = {}
    for r in rows:
        entry = seen.get(r.fon_kodu)
        if entry is None:
            seen[r.fon_kodu] = {
                "fon_kodu": r.fon_kodu,
                "fon_unvan": r.fon_unvan,
                "first_on": r.tarih,
                "last_on": r.tarih,
                "updated_at": now,
            }
            continue
        entry["first_on"] = min(entry["first_on"], r.tarih)
        entry["last_on"] = max(entry["last_on"], r.tarih)
        if entry["fon_unvan"] is None:
            entry["fon_unvan"] = r.fon_unvan
    await executor.execute(_UPSERT_INSTRUMENT_FROM_DAILY, list(seen.values()))
    return len(rows)


async def upsert_returns(executor: AsyncExecutor, rows: list[FundReturnRow], *, as_of: date, now: datetime) -> int:
    if not rows:
        return 0
    await executor.execute(
        _UPSERT_RETURNS,
        [
            {
                "fon_kodu": r.fon_kodu,
                "as_of": as_of,
                "getiri_1a": r.getiri_1a,
                "getiri_3a": r.getiri_3a,
                "getiri_6a": r.getiri_6a,
                "getiri_1y": r.getiri_1y,
                "getiri_ytd": r.getiri_ytd,
                "getiri_3y": r.getiri_3y,
                "getiri_5y": r.getiri_5y,
                "risk_degeri": r.risk_degeri,
                "kategori": r.kategori,
                "tefas_durum": r.tefas_durum,
                "ingested_at": now,
            }
            for r in rows
        ],
    )
    await executor.execute(
        _UPSERT_INSTRUMENT_FROM_RETURNS,
        [
            {
                "fon_kodu": r.fon_kodu,
                "fon_unvan": r.fon_unvan,
                "kategori": r.kategori,
                "risk_degeri": r.risk_degeri,
                "tefas_durum": r.tefas_durum,
                "as_of": as_of,
                "updated_at": now,
            }
            for r in rows
        ],
    )
    return len(rows)


async def set_founder(
    executor: AsyncExecutor, *, fund_codes: list[str], kurucu_kodu: str, kurucu_unvan: str, now: datetime
) -> int:
    """Attribute funds to their portfolio company. No-op for unknown codes."""
    if not fund_codes:
        return 0
    await executor.execute(
        _UPSERT_FOUNDER,
        [
            {"fon_kodu": code, "kurucu_kodu": kurucu_kodu, "kurucu_unvan": kurucu_unvan, "updated_at": now}
            for code in fund_codes
        ],
    )
    return len(fund_codes)


async def upsert_benchmarks(
    executor: AsyncExecutor, rows: list[BenchmarkRow], *, as_of: date, periyod: int, now: datetime
) -> int:
    if not rows:
        return 0
    await executor.execute(
        _UPSERT_BENCHMARK,
        [
            {
                "as_of": as_of,
                "periyod": periyod,
                "benchmark_kod": r.benchmark_kod,
                "getiri": r.getiri,
                "ingested_at": now,
            }
            for r in rows
        ],
    )
    return len(rows)


_UNATTRIBUTED = text(
    """
    SELECT count(*)
    FROM market_data.fund_instruments
    WHERE tefas_durum IS TRUE AND kurucu_kodu IS NULL
    """
)


async def unattributed_fund_count(executor: AsyncExecutor) -> int:
    """TEFAS-traded funds with no portfolio company yet.

    Attribution costs one request per portfolio company — sixty-two calls
    against a feed that throttles — and the answer only changes when a fund is
    launched or moved. So the sweep is driven by this count rather than by the
    cycle.
    """
    result = await executor.execute(_UNATTRIBUTED)
    row = result.fetchone()
    return int(row[0]) if row is not None else 0


async def coverage(executor: AsyncExecutor) -> dict[str, Any]:
    result = await executor.execute(_COVERAGE)
    row = result.fetchone()
    return dict(row._mapping) if row is not None else {}


async def stored_months(executor: AsyncExecutor) -> dict[date, int]:
    """Month start → sessions stored, for the backfill's skip decision."""
    result = await executor.execute(_STORED_MONTHS)
    return {row[0]: int(row[1]) for row in result.fetchall()}


async def fetch_universe(
    executor: AsyncExecutor, *, kategori: str | None = None, tefas_only: bool = True, limit: int = 3000
) -> list[dict[str, Any]]:
    result = await executor.execute(_UNIVERSE, {"kategori": kategori, "tefas_only": tefas_only, "limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_latest_benchmarks(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_LATEST_BENCHMARKS)
    return [dict(row._mapping) for row in result.fetchall()]


# --- F1: analytics ---------------------------------------------------------

_FUND_IDENTITY = text(
    """
    SELECT fon_kodu, kategori, tefas_durum
    FROM market_data.fund_instruments
    WHERE tefas_durum IS TRUE
    """
)

#: The deposit rate the Sharpe ratio is measured against. Read from the stored
#: benchmark rather than hard-coded, because it is not a constant — 3.85% over a
#: month, 40.01% over a year, and absent for the longer windows.
_RISK_FREE = text(
    """
    SELECT getiri
    FROM market_data.fund_benchmarks
    WHERE benchmark_kod = 'MEVDUAT FAIZI' AND periyod = :periyod
    ORDER BY as_of DESC
    LIMIT 1
    """
)

_ONE_YEAR_RETURNS = text(
    """
    SELECT DISTINCT ON (fon_kodu) fon_kodu, getiri_1y
    FROM market_data.fund_period_returns
    ORDER BY fon_kodu, as_of DESC
    """
)

_DAILY_SERIES = text(
    """
    SELECT fon_kodu, tarih, fiyat, pay_adedi, portfoy_buyukluk, yatirimci_sayisi
    FROM (
        SELECT fon_kodu, tarih, fiyat, pay_adedi, portfoy_buyukluk, yatirimci_sayisi,
               row_number() OVER (PARTITION BY fon_kodu ORDER BY tarih DESC) AS recency
        FROM market_data.fund_daily
        WHERE fon_kodu = ANY(:fund_codes) AND fiyat > 0
    ) ranked
    WHERE recency <= :sessions_back
    ORDER BY fon_kodu, tarih
    """
)

#: Month-close prices, from which monthly returns are derived in Python. Done in
#: SQL because it collapses 1.68M daily rows to about 100k monthly ones before
#: any of it crosses into the service.
_MONTH_CLOSES = text(
    """
    SELECT DISTINCT ON (fon_kodu, date_trunc('month', tarih))
           fon_kodu, date_trunc('month', tarih)::date AS ay, fiyat
    FROM market_data.fund_daily
    WHERE fiyat > 0 AND tarih >= :since
    ORDER BY fon_kodu, date_trunc('month', tarih), tarih DESC
    """
)

_UPSERT_ANALYTICS = text(
    """
    INSERT INTO market_data.fund_analytics
        (fon_kodu, as_of, seans_sayisi, ilk_seans, son_seans, ma50, ma200,
         ma50_uzaklik_pct, ma200_uzaklik_pct, trend, trend_nakit, vol_1y_pct, max_dd_1y_pct,
         max_dd_3y_pct, sharpe_1y, sortino_1y, calmar_1y, net_akis_1h, net_akis_1a,
         net_akis_3a, net_akis_1a_pct, yatirimci_degisim_1a, akis_bolunme_var,
         kategori_sira_1y, kategori_fon_sayisi, kategori_yenilen_ay,
         kategori_ay_sayisi, ingested_at)
    VALUES
        (:fon_kodu, :as_of, :seans_sayisi, :ilk_seans, :son_seans, :ma50, :ma200,
         :ma50_uzaklik_pct, :ma200_uzaklik_pct, :trend, :trend_nakit, :vol_1y_pct, :max_dd_1y_pct,
         :max_dd_3y_pct, :sharpe_1y, :sortino_1y, :calmar_1y, :net_akis_1h, :net_akis_1a,
         :net_akis_3a, :net_akis_1a_pct, :yatirimci_degisim_1a, :akis_bolunme_var,
         :kategori_sira_1y, :kategori_fon_sayisi, :kategori_yenilen_ay,
         :kategori_ay_sayisi, :ingested_at)
    ON CONFLICT (fon_kodu, as_of) DO UPDATE SET
        seans_sayisi = EXCLUDED.seans_sayisi,
        ilk_seans = EXCLUDED.ilk_seans,
        son_seans = EXCLUDED.son_seans,
        ma50 = EXCLUDED.ma50,
        ma200 = EXCLUDED.ma200,
        ma50_uzaklik_pct = EXCLUDED.ma50_uzaklik_pct,
        ma200_uzaklik_pct = EXCLUDED.ma200_uzaklik_pct,
        trend = EXCLUDED.trend,
        trend_nakit = EXCLUDED.trend_nakit,
        vol_1y_pct = EXCLUDED.vol_1y_pct,
        max_dd_1y_pct = EXCLUDED.max_dd_1y_pct,
        max_dd_3y_pct = EXCLUDED.max_dd_3y_pct,
        sharpe_1y = EXCLUDED.sharpe_1y,
        sortino_1y = EXCLUDED.sortino_1y,
        calmar_1y = EXCLUDED.calmar_1y,
        net_akis_1h = EXCLUDED.net_akis_1h,
        net_akis_1a = EXCLUDED.net_akis_1a,
        net_akis_3a = EXCLUDED.net_akis_3a,
        net_akis_1a_pct = EXCLUDED.net_akis_1a_pct,
        yatirimci_degisim_1a = EXCLUDED.yatirimci_degisim_1a,
        akis_bolunme_var = EXCLUDED.akis_bolunme_var,
        kategori_sira_1y = EXCLUDED.kategori_sira_1y,
        kategori_fon_sayisi = EXCLUDED.kategori_fon_sayisi,
        kategori_yenilen_ay = EXCLUDED.kategori_yenilen_ay,
        kategori_ay_sayisi = EXCLUDED.kategori_ay_sayisi,
        ingested_at = EXCLUDED.ingested_at
    """
)

_UPSERT_SPLIT = text(
    """
    INSERT INTO market_data.fund_unit_splits
        (fon_kodu, tarih, carpan, fiyat_orani, aum_orani, tespit_edildi)
    VALUES (:fon_kodu, :tarih, :carpan, :fiyat_orani, :aum_orani, :tespit_edildi)
    ON CONFLICT (fon_kodu, tarih) DO UPDATE SET
        carpan = EXCLUDED.carpan,
        fiyat_orani = EXCLUDED.fiyat_orani,
        aum_orani = EXCLUDED.aum_orani,
        tespit_edildi = EXCLUDED.tespit_edildi
    """
)

#: The radar's one query. Excess return over each yardstick is derived here
#: rather than stored, so there is only ever one place the fund's return and the
#: benchmark's live — subtracting them twice cannot disagree with itself.
_RADAR = text(
    """
    WITH latest_returns AS (
        SELECT DISTINCT ON (fon_kodu) *
        FROM market_data.fund_period_returns
        ORDER BY fon_kodu, as_of DESC
    ),
    latest_analytics AS (
        SELECT DISTINCT ON (fon_kodu) *
        FROM market_data.fund_analytics
        ORDER BY fon_kodu, as_of DESC
    ),
    yardstick AS (
        SELECT periyod, benchmark_kod, getiri
        FROM market_data.fund_benchmarks
        WHERE as_of = (SELECT max(as_of) FROM market_data.fund_benchmarks)
    )
    SELECT
        i.fon_kodu, i.fon_unvan, i.kategori, i.kurucu_unvan, i.risk_degeri,
        d.tarih AS son_seans, d.fiyat, d.portfoy_buyukluk, d.yatirimci_sayisi,
        d.gunluk_getiri_pct, d.onceki_tarih AS onceki_seans,
        r.getiri_1a, r.getiri_3a, r.getiri_6a, r.getiri_1y, r.getiri_ytd,
        r.getiri_3y, r.getiri_5y,
        r.getiri_1y - (SELECT getiri FROM yardstick WHERE periyod = 12 AND benchmark_kod = 'TUFE')
            AS reel_getiri_1y,
        r.getiri_1y - (SELECT getiri FROM yardstick WHERE periyod = 12 AND benchmark_kod = 'MEVDUAT FAIZI')
            AS mevduat_farki_1y,
        r.getiri_1y - (SELECT getiri FROM yardstick WHERE periyod = 12 AND benchmark_kod = 'BIST100')
            AS bist100_farki_1y,
        r.getiri_1a - (SELECT getiri FROM yardstick WHERE periyod = 1 AND benchmark_kod = 'TUFE')
            AS reel_getiri_1a,
        a.trend, a.trend_nakit, a.ma50_uzaklik_pct, a.ma200_uzaklik_pct, a.vol_1y_pct,
        a.max_dd_1y_pct, a.max_dd_3y_pct, a.sharpe_1y, a.sortino_1y, a.calmar_1y,
        a.net_akis_1h, a.net_akis_1a, a.net_akis_3a, a.net_akis_1a_pct,
        a.yatirimci_degisim_1a, a.akis_bolunme_var,
        a.kategori_sira_1y, a.kategori_fon_sayisi,
        a.kategori_yenilen_ay, a.kategori_ay_sayisi, a.seans_sayisi, a.ilk_seans
    FROM market_data.fund_instruments i
    LEFT JOIN latest_returns r ON r.fon_kodu = i.fon_kodu
    LEFT JOIN latest_analytics a ON a.fon_kodu = i.fon_kodu
    LEFT JOIN LATERAL (
        -- The last two sessions, not one: the day's move is the whole reason
        -- the second row is read, and deriving it here keeps it correct
        -- between analytics rebuilds rather than as of the last one.
        SELECT
            tarih, fiyat, portfoy_buyukluk, yatirimci_sayisi,
            onceki_tarih,
            CASE WHEN onceki_fiyat > 0 THEN (fiyat / onceki_fiyat - 1) * 100 END AS gunluk_getiri_pct
        FROM (
            SELECT
                tarih, fiyat, portfoy_buyukluk, yatirimci_sayisi,
                lead(tarih) OVER (ORDER BY tarih DESC) AS onceki_tarih,
                lead(fiyat) OVER (ORDER BY tarih DESC) AS onceki_fiyat,
                row_number() OVER (ORDER BY tarih DESC) AS rn
            FROM market_data.fund_daily
            WHERE fon_kodu = i.fon_kodu AND fiyat > 0
            ORDER BY tarih DESC
            LIMIT 2
        ) w
        WHERE rn = 1
    ) d ON TRUE
    WHERE i.tefas_durum IS TRUE
      AND (CAST(:kategori AS TEXT) IS NULL OR i.kategori = CAST(:kategori AS TEXT))
    ORDER BY d.portfoy_buyukluk DESC NULLS LAST
    LIMIT :limit
    """
)


async def fetch_fund_identity(executor: AsyncExecutor) -> dict[str, dict[str, Any]]:
    """Tradeable funds keyed by code, with the category they are ranked inside."""
    result = await executor.execute(_FUND_IDENTITY)
    return {str(row[0]): dict(row._mapping) for row in result.fetchall()}


async def fetch_risk_free_rate(executor: AsyncExecutor, *, periyod: int) -> float | None:
    """The deposit rate over ``periyod`` months, or None where none is stored."""
    result = await executor.execute(_RISK_FREE, {"periyod": periyod})
    row = result.fetchone()
    return float(row[0]) if row is not None and row[0] is not None else None


async def fetch_one_year_returns(executor: AsyncExecutor) -> dict[str, float | None]:
    result = await executor.execute(_ONE_YEAR_RETURNS)
    return {str(row[0]): (float(row[1]) if row[1] is not None else None) for row in result.fetchall()}


async def fetch_daily_series(
    executor: AsyncExecutor, *, fund_codes: list[str], sessions_back: int
) -> list[dict[str, Any]]:
    """The trailing sessions for a batch of funds, oldest first within a fund."""
    if not fund_codes:
        return []
    result = await executor.execute(_DAILY_SERIES, {"fund_codes": fund_codes, "sessions_back": sessions_back})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_monthly_returns(executor: AsyncExecutor, *, months: int, as_of: date) -> dict[str, dict[date, float]]:
    """Month-over-month returns per fund, derived from month-close prices.

    A month whose predecessor is missing is skipped rather than chained across
    the gap, which would present a two-month return as a one-month one.

    ``as_of`` is passed in rather than read here: the platform's clock is the
    only source of "now", and a repository reaching for the wall clock is how a
    replay silently measures against today.
    """
    year, month = as_of.year, as_of.month - months
    while month <= 0:
        month += 12
        year -= 1
    result = await executor.execute(_MONTH_CLOSES, {"since": date(year, month, 1)})

    closes: dict[str, dict[date, float]] = {}
    for row in result.fetchall():
        closes.setdefault(str(row[0]), {})[row[1]] = float(row[2])

    out: dict[str, dict[date, float]] = {}
    for fon_kodu, by_month in closes.items():
        ordered = sorted(by_month)
        returns: dict[date, float] = {}
        for previous, current in zip(ordered, ordered[1:], strict=False):
            gap = (current.year - previous.year) * 12 + current.month - previous.month
            if gap != 1 or by_month[previous] <= 0:
                continue
            returns[current] = by_month[current] / by_month[previous] - 1.0
        if returns:
            out[fon_kodu] = returns
    return out


async def upsert_analytics(executor: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_ANALYTICS, rows)
    return len(rows)


async def upsert_splits(executor: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_SPLIT, rows)
    return len(rows)


async def fetch_radar(
    executor: AsyncExecutor, *, kategori: str | None = None, limit: int = 3000
) -> list[dict[str, Any]]:
    result = await executor.execute(_RADAR, {"kategori": kategori, "limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]


_SPLITS = text(
    """
    SELECT fon_kodu, tarih, carpan, fiyat_orani, aum_orani
    FROM market_data.fund_unit_splits
    ORDER BY tarih DESC
    """
)


#: Unit splits over the WHOLE stored history, not just the window the metrics
#: read. Detection is the same test the pure function applies — price and units
#: move hard in opposite directions while the fund's value does not — but doing
#: it in SQL means five years of every fund can be scanned without any of it
#: crossing into the service, so the record is complete rather than as deep as
#: whatever the last analytics window happened to be.
_SCAN_SPLITS = text(
    """
    WITH stepped AS (
        SELECT fon_kodu, tarih, fiyat, pay_adedi,
               lag(fiyat) OVER w AS onceki_fiyat,
               lag(pay_adedi) OVER w AS onceki_pay
        FROM market_data.fund_daily
        -- Filtered INSIDE the window, not after it: a placeholder row left in
        -- place would become the `lag` of the next real session and drop a
        -- genuine split from detection.
        WHERE fiyat > 0 AND pay_adedi > 0
        WINDOW w AS (PARTITION BY fon_kodu ORDER BY tarih)
    )
    SELECT fon_kodu, tarih,
           pay_adedi / onceki_pay AS carpan,
           fiyat / onceki_fiyat AS fiyat_orani,
           (fiyat / onceki_fiyat) * (pay_adedi / onceki_pay) AS aum_orani
    FROM stepped
    WHERE onceki_fiyat > 0 AND onceki_pay > 0 AND fiyat > 0 AND pay_adedi > 0
      AND abs(fiyat / onceki_fiyat - 1) > :price_move
      AND abs((fiyat / onceki_fiyat) * (pay_adedi / onceki_pay) - 1) <= :aum_tolerance
    ORDER BY fon_kodu, tarih
    """
)


async def scan_splits(executor: AsyncExecutor, *, price_move: float, aum_tolerance: float) -> list[dict[str, Any]]:
    result = await executor.execute(_SCAN_SPLITS, {"price_move": price_move, "aum_tolerance": aum_tolerance})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_splits(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_SPLITS)
    return [dict(row._mapping) for row in result.fetchall()]


# --- F3: one fund in detail -------------------------------------------------

_FUND_DETAIL = text(
    """
    SELECT i.fon_kodu, i.fon_unvan, i.kategori, i.kurucu_kodu, i.kurucu_unvan,
           i.risk_degeri, i.tefas_durum, i.first_seen_on, i.last_seen_on,
           r.getiri_1a, r.getiri_3a, r.getiri_6a, r.getiri_1y, r.getiri_ytd,
           r.getiri_3y, r.getiri_5y, r.as_of AS getiri_as_of,
           a.trend, a.trend_nakit, a.ma50, a.ma200, a.ma50_uzaklik_pct, a.ma200_uzaklik_pct,
           a.vol_1y_pct, a.max_dd_1y_pct, a.max_dd_3y_pct,
           a.sharpe_1y, a.sortino_1y, a.calmar_1y,
           a.net_akis_1h, a.net_akis_1a, a.net_akis_3a, a.net_akis_1a_pct,
           a.yatirimci_degisim_1a, a.akis_bolunme_var,
           a.kategori_sira_1y, a.kategori_fon_sayisi,
           a.kategori_yenilen_ay, a.kategori_ay_sayisi, a.seans_sayisi, a.ilk_seans,
           d.tarih AS son_seans, d.fiyat, d.pay_adedi, d.portfoy_buyukluk, d.yatirimci_sayisi,
           d.gunluk_getiri_pct, d.onceki_tarih AS onceki_seans
    FROM market_data.fund_instruments i
    LEFT JOIN LATERAL (
        SELECT * FROM market_data.fund_period_returns
        WHERE fon_kodu = i.fon_kodu ORDER BY as_of DESC LIMIT 1
    ) r ON TRUE
    LEFT JOIN LATERAL (
        SELECT * FROM market_data.fund_analytics
        WHERE fon_kodu = i.fon_kodu ORDER BY as_of DESC LIMIT 1
    ) a ON TRUE
    LEFT JOIN LATERAL (
        -- Two sessions, so the page can show what the fund did TODAY beside
        -- what it did over a year. Every other measure here trails a month or
        -- more; this is the only one that answers "what just happened".
        SELECT
            tarih, fiyat, pay_adedi, portfoy_buyukluk, yatirimci_sayisi, onceki_tarih,
            CASE WHEN onceki_fiyat > 0 THEN (fiyat / onceki_fiyat - 1) * 100 END AS gunluk_getiri_pct
        FROM (
            SELECT
                tarih, fiyat, pay_adedi, portfoy_buyukluk, yatirimci_sayisi,
                lead(tarih) OVER (ORDER BY tarih DESC) AS onceki_tarih,
                lead(fiyat) OVER (ORDER BY tarih DESC) AS onceki_fiyat,
                row_number() OVER (ORDER BY tarih DESC) AS rn
            FROM market_data.fund_daily
            WHERE fon_kodu = i.fon_kodu AND fiyat > 0 ORDER BY tarih DESC LIMIT 2
        ) w
        WHERE rn = 1
    ) d ON TRUE
    WHERE i.fon_kodu = :fon_kodu
    """
)

_FUND_SERIES = text(
    """
    SELECT tarih, fiyat, pay_adedi, portfoy_buyukluk, yatirimci_sayisi
    FROM market_data.fund_daily
    WHERE fon_kodu = :fon_kodu AND tarih >= :since AND fiyat > 0
    ORDER BY tarih
    """
)

#: The peer line on the detail chart: the median member of this fund's own
#: category, each member indexed to its own first close in the window.
#:
#: The eligibility filter is the part that matters. A fund launched halfway
#: through the window would enter the median at 100 on its first day and drag
#: the whole line down towards 100 from that point — an artefact of when funds
#: launched, drawn as if it were peer performance. So only members already
#: trading within a few sessions of the window's start are counted.
_CATEGORY_INDEX = text(
    """
    WITH window_funds AS (
        SELECT d.fon_kodu, min(d.tarih) AS ilk
        FROM market_data.fund_daily d
        JOIN market_data.fund_instruments i USING (fon_kodu)
        WHERE i.kategori = :kategori AND i.tefas_durum IS TRUE
          AND d.tarih >= :since AND d.fiyat > 0
        GROUP BY 1
    ),
    eligible AS (
        SELECT fon_kodu FROM window_funds
        -- CAST, not a bare bind: `date + $n` with an untyped parameter is
        -- ambiguous between date+integer and date+interval, and Postgres
        -- refuses the statement rather than picking one.
        WHERE ilk <= (SELECT min(ilk) FROM window_funds) + CAST(:grace_days AS INTEGER)
    ),
    based AS (
        SELECT d.fon_kodu, d.tarih, d.fiyat,
               first_value(d.fiyat) OVER (PARTITION BY d.fon_kodu ORDER BY d.tarih) AS baz
        FROM market_data.fund_daily d
        JOIN eligible e USING (fon_kodu)
        WHERE d.tarih >= :since AND d.fiyat > 0
    )
    SELECT tarih,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY fiyat / baz) AS oran,
           count(*) AS uye
    FROM based
    WHERE baz > 0
    GROUP BY tarih
    ORDER BY tarih
    """
)

_FUND_SPLITS = text(
    """
    SELECT tarih, carpan, fiyat_orani, aum_orani
    FROM market_data.fund_unit_splits
    WHERE fon_kodu = :fon_kodu
    ORDER BY tarih
    """
)

_BENCHMARKS_ALL_PERIODS = text(
    """
    SELECT periyod, benchmark_kod, getiri, as_of
    FROM market_data.fund_benchmarks
    WHERE as_of = (SELECT max(as_of) FROM market_data.fund_benchmarks)
    ORDER BY periyod, benchmark_kod
    """
)


async def fetch_fund_detail(executor: AsyncExecutor, *, fon_kodu: str) -> dict[str, Any] | None:
    result = await executor.execute(_FUND_DETAIL, {"fon_kodu": fon_kodu})
    row = result.fetchone()
    return dict(row._mapping) if row is not None else None


async def fetch_fund_series(executor: AsyncExecutor, *, fon_kodu: str, since: date) -> list[dict[str, Any]]:
    result = await executor.execute(_FUND_SERIES, {"fon_kodu": fon_kodu, "since": since})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_category_index(
    executor: AsyncExecutor, *, kategori: str, since: date, grace_days: int = 10
) -> list[dict[str, Any]]:
    """Median peer path, or an empty list where the category has no population."""
    result = await executor.execute(_CATEGORY_INDEX, {"kategori": kategori, "since": since, "grace_days": grace_days})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_fund_splits(executor: AsyncExecutor, *, fon_kodu: str) -> list[dict[str, Any]]:
    result = await executor.execute(_FUND_SPLITS, {"fon_kodu": fon_kodu})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_all_benchmarks(executor: AsyncExecutor) -> list[dict[str, Any]]:
    """Every stored period, so the return table can compare each window."""
    result = await executor.execute(_BENCHMARKS_ALL_PERIODS)
    return [dict(row._mapping) for row in result.fetchall()]


# --- F4: announcements ------------------------------------------------------

_MATCHING_UNIVERSE = text(
    """
    SELECT fon_kodu, fon_unvan, kurucu_kodu, kurucu_unvan
    FROM market_data.fund_instruments
    """
)

_UPSERT_DISCLOSURE = text(
    """
    INSERT INTO market_data.fund_disclosures
        (kaynak, dis_id, baslik, ozet, yayin_tarihi, url, referans, ingested_at)
    VALUES (:kaynak, :dis_id, :baslik, :ozet, :yayin_tarihi, :url, :referans, :ingested_at)
    ON CONFLICT (kaynak, dis_id) DO UPDATE SET
        baslik = EXCLUDED.baslik,
        ozet = EXCLUDED.ozet,
        url = EXCLUDED.url,
        referans = EXCLUDED.referans,
        ingested_at = EXCLUDED.ingested_at
    """
)

#: The publication date is NOT refreshed on conflict. A newswire item re-read on
#: a later poll would otherwise walk forward to today every cycle and sit
#: permanently at the top of the feed.
_UPSERT_LINK = text(
    """
    INSERT INTO market_data.fund_disclosure_links (kaynak, dis_id, fon_kodu, kurucu_kodu, eslesme)
    VALUES (:kaynak, :dis_id, :fon_kodu, :kurucu_kodu, :eslesme)
    ON CONFLICT (kaynak, dis_id, fon_kodu) DO UPDATE SET
        kurucu_kodu = EXCLUDED.kurucu_kodu,
        eslesme = EXCLUDED.eslesme
    """
)

_SEEN_BULLETINS = text("SELECT yil, sayi FROM market_data.spk_bulletins")

_RECORD_BULLETIN = text(
    """
    INSERT INTO market_data.spk_bulletins (yil, sayi, url, bulten_tarihi, madde_sayisi, islenen)
    VALUES (:yil, :sayi, :url, :bulten_tarihi, :madde_sayisi, :islenen)
    ON CONFLICT (yil, sayi) DO UPDATE SET
        url = EXCLUDED.url,
        bulten_tarihi = EXCLUDED.bulten_tarihi,
        madde_sayisi = EXCLUDED.madde_sayisi,
        islenen = EXCLUDED.islenen
    """
)

#: One fund's announcements: those naming the fund itself, plus those naming
#: only its manager. `eslesme` travels so the page can distinguish "this fund
#: was liquidated" from "its manager was in the news".
_DISCLOSURES_FOR_FUND = text(
    """
    SELECT DISTINCT d.kaynak, d.dis_id, d.baslik, d.ozet, d.yayin_tarihi, d.url,
                    d.referans, l.eslesme
    FROM market_data.fund_disclosures d
    JOIN market_data.fund_disclosure_links l
      ON l.kaynak = d.kaynak AND l.dis_id = d.dis_id
    WHERE l.fon_kodu = :fon_kodu
       OR (l.eslesme = 'kurucu' AND l.kurucu_kodu = :kurucu_kodu)
    ORDER BY d.yayin_tarihi DESC
    LIMIT :limit
    """
)

_RECENT_DISCLOSURES = text(
    """
    SELECT d.kaynak, d.dis_id, d.baslik, d.ozet, d.yayin_tarihi, d.url, d.referans,
           count(*) FILTER (WHERE l.eslesme = 'fon') AS fon_sayisi,
           count(*) FILTER (WHERE l.eslesme = 'kurucu') AS kurucu_sayisi
    FROM market_data.fund_disclosures d
    LEFT JOIN market_data.fund_disclosure_links l
      ON l.kaynak = d.kaynak AND l.dis_id = d.dis_id
    WHERE (CAST(:kaynak AS TEXT) IS NULL OR d.kaynak = CAST(:kaynak AS TEXT))
    GROUP BY d.kaynak, d.dis_id, d.baslik, d.ozet, d.yayin_tarihi, d.url, d.referans
    ORDER BY d.yayin_tarihi DESC
    LIMIT :limit
    """
)


async def fetch_matching_universe(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_MATCHING_UNIVERSE)
    return [dict(row._mapping) for row in result.fetchall()]


async def upsert_disclosures(executor: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_DISCLOSURE, rows)
    return len(rows)


async def upsert_disclosure_links(executor: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    # Duplicates inside one batch would make the statement conflict with itself
    # under ON CONFLICT, which Postgres refuses outright.
    unique = {(r["kaynak"], r["dis_id"], r["fon_kodu"]): r for r in rows}
    await executor.execute(_UPSERT_LINK, list(unique.values()))
    return len(unique)


async def fetch_seen_bulletins(executor: AsyncExecutor) -> set[tuple[int, int]]:
    result = await executor.execute(_SEEN_BULLETINS)
    return {(int(row[0]), int(row[1])) for row in result.fetchall()}


async def record_bulletin(
    executor: AsyncExecutor,
    *,
    year: int,
    number: int,
    url: str,
    items: int,
    published_on: date | None,
    now: datetime,
) -> None:
    await executor.execute(
        _RECORD_BULLETIN,
        {
            "yil": year,
            "sayi": number,
            "url": url,
            "bulten_tarihi": published_on,
            "madde_sayisi": items,
            "islenen": now,
        },
    )


async def fetch_disclosures_for_fund(
    executor: AsyncExecutor, *, fon_kodu: str, kurucu_kodu: str | None, limit: int = 40
) -> list[dict[str, Any]]:
    result = await executor.execute(
        _DISCLOSURES_FOR_FUND, {"fon_kodu": fon_kodu, "kurucu_kodu": kurucu_kodu, "limit": limit}
    )
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_recent_disclosures(
    executor: AsyncExecutor, *, kaynak: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    result = await executor.execute(_RECENT_DISCLOSURES, {"kaynak": kaynak, "limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]


# --- F6: hand-entered holdings ----------------------------------------------

_INSERT_HOLDING = text(
    """
    INSERT INTO market_data.fund_holdings
        (fon_kodu, adet, birim_maliyet, alim_tarihi, not_metni, created_at, updated_at)
    VALUES (:fon_kodu, :adet, :birim_maliyet, :alim_tarihi, :not_metni, :now, :now)
    RETURNING id
    """
)

_DELETE_HOLDING = text("DELETE FROM market_data.fund_holdings WHERE id = :id RETURNING id")

#: Each holding with the fund's latest stored session and identity. LEFT JOINs
#: throughout: a holding in a fund the ingest has not reached yet is still a
#: holding, and dropping it would make money disappear from the operator's book.
_HOLDINGS = text(
    """
    SELECT h.id, h.fon_kodu, h.adet, h.birim_maliyet, h.alim_tarihi, h.not_metni,
           i.fon_unvan, i.kategori,
           d.tarih AS son_seans, d.fiyat AS son_fiyat
    FROM market_data.fund_holdings h
    LEFT JOIN market_data.fund_instruments i ON i.fon_kodu = h.fon_kodu
    LEFT JOIN LATERAL (
        SELECT tarih, fiyat
        FROM market_data.fund_daily
        WHERE fon_kodu = h.fon_kodu AND fiyat > 0
        ORDER BY tarih DESC
        LIMIT 1
    ) d ON TRUE
    ORDER BY h.alim_tarihi DESC, h.id DESC
    """
)

_SPLITS_FOR_FUNDS = text(
    """
    SELECT fon_kodu, tarih
    FROM market_data.fund_unit_splits
    WHERE fon_kodu = ANY(:fund_codes)
    """
)

_FUND_EXISTS = text("SELECT 1 FROM market_data.fund_instruments WHERE fon_kodu = :fon_kodu")


async def insert_holding(
    executor: AsyncExecutor,
    *,
    fon_kodu: str,
    adet: float,
    birim_maliyet: float,
    alim_tarihi: date,
    not_metni: str | None,
    now: datetime,
) -> int:
    result = await executor.execute(
        _INSERT_HOLDING,
        {
            "fon_kodu": fon_kodu,
            "adet": adet,
            "birim_maliyet": birim_maliyet,
            "alim_tarihi": alim_tarihi,
            "not_metni": not_metni,
            "now": now,
        },
    )
    row = result.fetchone()
    return int(row[0])


async def delete_holding(executor: AsyncExecutor, *, holding_id: int) -> bool:
    """True when a row was removed. False means it was already gone."""
    result = await executor.execute(_DELETE_HOLDING, {"id": holding_id})
    return result.fetchone() is not None


async def fetch_holdings(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_HOLDINGS)
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_splits_for(executor: AsyncExecutor, *, fund_codes: list[str]) -> dict[str, set[date]]:
    """Split dates per fund, so a holding spanning one can be flagged."""
    if not fund_codes:
        return {}
    result = await executor.execute(_SPLITS_FOR_FUNDS, {"fund_codes": fund_codes})
    out: dict[str, set[date]] = {}
    for row in result.fetchall():
        out.setdefault(str(row[0]), set()).add(row[1])
    return out


async def fund_exists(executor: AsyncExecutor, *, fon_kodu: str) -> bool:
    result = await executor.execute(_FUND_EXISTS, {"fon_kodu": fon_kodu})
    return result.fetchone() is not None


# --- F9: forecast log and its scoring ---------------------------------------

#: One call per fund, per horizon, per source, per day. The single-fund read is
#: a button the operator can press repeatedly; without the conflict clause a
#: fund clicked ten times would enter the scoreboard as ten calls, and the hit
#: rate would partly measure how often a page was refreshed.
_INSERT_FORECAST = text(
    """
    INSERT INTO market_data.fund_forecasts
        (fon_kodu, yapildi, ufuk, kaynak, yon, guven, dayanak, gerekce, baz_fiyat, baz_tarih,
         backend, model, prompt_version)
    VALUES
        (:fon_kodu, :yapildi, :ufuk, :kaynak, :yon, :guven, :dayanak, :gerekce, :baz_fiyat, :baz_tarih,
         :backend, :model, :prompt_version)
    ON CONFLICT DO NOTHING
    """
)

#: Calls whose horizon has elapsed and that have not been scored. The base price
#: comes from the row rather than being re-derived: rebasing later would move a
#: call onto a price it was never made at, and TEFAS does revise a published NAV.
_UNSCORED_FORECASTS = text(
    """
    SELECT f.id, f.fon_kodu, f.ufuk, f.kaynak, f.yon, f.baz_fiyat, f.baz_tarih
    FROM market_data.fund_forecasts f
    WHERE f.puanlandi IS NULL
      AND f.baz_fiyat IS NOT NULL
      AND f.baz_tarih IS NOT NULL
      AND f.baz_tarih + CAST(:elapsed_days AS INTEGER) <= :today
      AND f.ufuk = :ufuk
    """
)

_SCORE_FORECAST = text(
    """
    UPDATE market_data.fund_forecasts
    SET puanlandi = :now,
        gerceklesen_getiri_pct = :getiri,
        nakit_getiri_pct = :nakit,
        isabet = :isabet
    WHERE id = :id
    """
)

#: The scoreboard. Unscored calls are counted separately rather than folded in:
#: "not yet knowable" is not "wrong", and a hit rate that quietly treats pending
#: calls as misses would understate the method early and overstate it later.
_FORECAST_SCOREBOARD = text(
    """
    SELECT kaynak,
           ufuk,
           count(*) AS toplam,
           count(*) FILTER (WHERE puanlandi IS NOT NULL) AS puanlanan,
           count(*) FILTER (WHERE isabet IS TRUE) AS isabet,
           avg(gerceklesen_getiri_pct) FILTER (WHERE puanlandi IS NOT NULL) AS ort_getiri,
           avg(nakit_getiri_pct) FILTER (WHERE puanlandi IS NOT NULL) AS ort_nakit
    FROM market_data.fund_forecasts
    GROUP BY kaynak, ufuk
    """
)

_RECENT_FORECASTS = text(
    """
    SELECT id, fon_kodu, yapildi, ufuk, kaynak, yon, guven, dayanak, gerekce, baz_fiyat, baz_tarih,
           backend, model, puanlandi, gerceklesen_getiri_pct, nakit_getiri_pct, isabet
    FROM market_data.fund_forecasts
    ORDER BY yapildi DESC, id DESC
    LIMIT :limit
    """
)

_PRICE_ON_OR_AFTER = text(
    """
    SELECT tarih, fiyat
    FROM market_data.fund_daily
    WHERE fon_kodu = :fon_kodu AND tarih >= :since AND fiyat > 0
    ORDER BY tarih
    LIMIT 1
    """
)


async def insert_forecasts(executor: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    """Returns how many calls were actually stored, not how many were offered.

    A re-run of the same read on the same day writes nothing, and the caller
    reports that honestly rather than claiming a log entry it did not make.
    """
    if not rows:
        return 0
    written = 0
    for row in rows:
        result = await executor.execute(_INSERT_FORECAST, row)
        written += int(result.rowcount or 0)
    return written


async def fetch_unscored_forecasts(
    executor: AsyncExecutor, *, ufuk: str, elapsed_days: int, today: date
) -> list[dict[str, Any]]:
    result = await executor.execute(_UNSCORED_FORECASTS, {"ufuk": ufuk, "elapsed_days": elapsed_days, "today": today})
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_price_on_or_after(executor: AsyncExecutor, *, fon_kodu: str, since: date) -> tuple[date, float] | None:
    """The first stored session at or after a date. None where the fund stopped
    reporting, which is itself a result the scorer has to handle."""
    result = await executor.execute(_PRICE_ON_OR_AFTER, {"fon_kodu": fon_kodu, "since": since})
    row = result.fetchone()
    return (row[0], float(row[1])) if row is not None else None


async def score_forecast(
    executor: AsyncExecutor,
    *,
    forecast_id: int,
    realised_pct: float,
    cash_pct: float | None,
    hit: bool,
    now: datetime,
) -> None:
    await executor.execute(
        _SCORE_FORECAST,
        {
            "id": forecast_id,
            "getiri": realised_pct,
            "nakit": cash_pct,
            "isabet": hit,
            "now": now,
        },
    )


async def fetch_forecast_scoreboard(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_FORECAST_SCOREBOARD)
    return [dict(row._mapping) for row in result.fetchall()]


async def fetch_recent_forecasts(executor: AsyncExecutor, *, limit: int = 100) -> list[dict[str, Any]]:
    result = await executor.execute(_RECENT_FORECASTS, {"limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]


_BENCHMARK_RETURN = text(
    """
    SELECT getiri
    FROM market_data.fund_benchmarks
    WHERE benchmark_kod = :kod AND periyod = :periyod
    ORDER BY as_of DESC
    LIMIT 1
    """
)

_LATEST_PRICE = text(
    """
    SELECT tarih, fiyat
    FROM market_data.fund_daily
    WHERE fon_kodu = :fon_kodu AND fiyat > 0
    ORDER BY tarih DESC
    LIMIT 1
    """
)


async def fetch_benchmark_return(executor: AsyncExecutor, *, kod: str, periyod: int) -> float | None:
    """One yardstick's return over one window, most recently published."""
    result = await executor.execute(_BENCHMARK_RETURN, {"kod": kod, "periyod": periyod})
    row = result.fetchone()
    return float(row[0]) if row is not None and row[0] is not None else None


async def fetch_latest_price(executor: AsyncExecutor, *, fon_kodu: str) -> tuple[date, float] | None:
    """The fund's last published session. The price a call is anchored to."""
    result = await executor.execute(_LATEST_PRICE, {"fon_kodu": fon_kodu})
    row = result.fetchone()
    return (row[0], float(row[1])) if row is not None else None


# --- F10: the trading day ---------------------------------------------------

#: Every fund's last move, derived from the two most recent stored sessions.
#: The formula is TEFAS's own: verified against its ``gunlukGetiri`` field on
#: three funds, exact to four decimals. It is derived rather than fetched
#: because the fetch is one call per fund and this is one query for all of them.
_DAY_MOVES = text(
    """
    SELECT
        i.fon_kodu, i.fon_unvan, i.kategori,
        d.tarih AS seans, d.onceki_tarih AS onceki_seans, d.fiyat,
        d.gunluk_getiri_pct, d.portfoy_buyukluk
    FROM market_data.fund_instruments i
    JOIN LATERAL (
        SELECT
            tarih, fiyat, portfoy_buyukluk, onceki_tarih,
            CASE WHEN onceki_fiyat > 0 THEN (fiyat / onceki_fiyat - 1) * 100 END AS gunluk_getiri_pct
        FROM (
            SELECT
                tarih, fiyat, portfoy_buyukluk,
                lead(tarih) OVER (ORDER BY tarih DESC) AS onceki_tarih,
                lead(fiyat) OVER (ORDER BY tarih DESC) AS onceki_fiyat,
                row_number() OVER (ORDER BY tarih DESC) AS rn
            FROM market_data.fund_daily
            WHERE fon_kodu = i.fon_kodu AND fiyat > 0
            ORDER BY tarih DESC
            LIMIT 2
        ) w
        WHERE rn = 1
    ) d ON TRUE
    WHERE i.tefas_durum IS TRUE
      AND d.gunluk_getiri_pct IS NOT NULL
      -- Only funds that traded on the newest session anyone traded on. A fund
      -- that stopped reporting last month would otherwise contribute a stale
      -- move to today's breadth count.
      AND d.tarih = (SELECT max(tarih) FROM market_data.fund_daily)
    """
)


async def fetch_day_moves(executor: AsyncExecutor) -> list[dict[str, Any]]:
    """Every fund's move on the newest stored session."""
    result = await executor.execute(_DAY_MOVES)
    return [dict(row._mapping) for row in result.fetchall()]
