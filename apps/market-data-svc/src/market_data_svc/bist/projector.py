"""Publishing BIST sessions as candles, so the chart page can draw them.

The chart, its indicators, the levels engine and the watchlist all read
``market_data.candles``. Giving BIST its own reader would mean reimplementing
every one of them, so the stored sessions are projected into that table under
their own exchange id — the same move the US lane made for its adjusted series
(``alpaca_adj``).

**What is fabricated, and why that is stated rather than hidden.** The source
publishes close-only history: open, high, low and volume exist only for sessions
the ingest saw live. A candle row cannot hold a null there, so a back-filled
session is written flat — open = high = low = close, volume 0. That is the
honest rendering of a close-only series and every charting system does it, but
it has one dangerous consequence: any indicator that reads the intrabar RANGE
(ATR, and anything built on it) computes zero on those bars and reports it with
full confidence. The dashboard therefore refuses those overlays for this
exchange rather than drawing a flat line that looks like a measurement.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from market_data_svc.bist import intraday, repository
from market_data_svc.bist.client import ISTANBUL
from market_data_svc.candle_query import AsyncExecutor
from platform_observability import get_logger

logger = get_logger(__name__)


def _num(value: Any) -> float | None:
    return float(value) if value is not None else None


#: The exchange id BIST sessions are published under. Its own id, not 'bist-XU',
#: because the chart's exchange picker is the only place a reader learns which
#: market they are looking at.
BIST_EXCHANGE = "bist"

BIST_INTERVAL = "1d"

#: Hourly bars go straight into the candle table rather than through a stored
#: table of their own. The daily lane has one because the live quote enriches a
#: session after the fact; there is no equivalent for an hour, so the extra hop
#: would buy nothing.
BIST_HOURLY_INTERVAL = "1h"

#: A daily bar is stamped at the SESSION OPEN, 10:00 Istanbul, not at local
#: midnight.
#:
#: The US lane stamps local midnight and it reads correctly, because New York is
#: BEHIND UTC — midnight ET is 05:00 UTC on the same calendar day. Istanbul is
#: ahead, so its midnight is 21:00 UTC on the PREVIOUS day, and every BIST bar
#: would sit one day early on any UTC axis. Verified: the meta endpoint reported
#: a 2026-09-02 session as last_open_time 2026-09-01.
#:
#: 10:00 +03:00 is 07:00 UTC — the same calendar day in both zones, and it is
#: also simply true: that is when the session starts.
_DAY_OPEN = time(10, 0)

#: Borsa Istanbul's continuous session ends at 18:10 local.
_DAY_CLOSE = time(18, 10)

_PROJECT = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count, created_at)
    VALUES
        (:exchange, :symbol, :interval, :open_time, :close_time,
         :open, :high, :low, :close, :volume, :quote_volume, :trade_count, NOW())
    ON CONFLICT (exchange, symbol, interval, open_time) DO UPDATE SET
        -- Updated rather than ignored: a session first written close-only gets
        -- its real open/high/low/volume once the evening cycle enriches it, and
        -- DO NOTHING would freeze the flat version forever.
        open = EXCLUDED.open,
        high = EXCLUDED.high,
        low = EXCLUDED.low,
        close = EXCLUDED.close,
        volume = EXCLUDED.volume,
        trade_count = EXCLUDED.trade_count
    """
)

#: Only sessions newer than what the candle table already holds for a ticker,
#: plus a short overlap so a session that was flat when first written is
#: revisited once its real open and volume arrive.
_TO_PROJECT = text(
    """
    WITH published AS (
        SELECT symbol, max(open_time) AS son
        FROM market_data.candles
        WHERE exchange = :exchange AND interval = :interval
        GROUP BY symbol
    )
    SELECT d.ticker, d.tarih, d.kapanis, d.acilis, d.yuksek, d.dusuk, d.hacim, d.islem_adedi
    FROM market_data.bist_daily d
    LEFT JOIN published p ON p.symbol = d.ticker
    WHERE d.kapanis > 0
      AND (p.son IS NULL OR d.tarih >= (p.son AT TIME ZONE 'Europe/Istanbul')::date - CAST(:overlap_days AS INTEGER))
    ORDER BY d.ticker, d.tarih
    """
)

#: Days of already-published history revisited each pass. Small: the only thing
#: that changes about a settled session is the enrichment landing on the newest
#: one, which is well inside this.
_OVERLAP_DAYS = 5


def to_candle(row: dict[str, Any]) -> dict[str, Any]:
    """One stored session as a candle row.

    Where the source gave only a close, the bar is flat rather than invented:
    a fabricated range would be indistinguishable from a real one downstream.
    """
    close = Decimal(str(row["kapanis"]))
    open_ = Decimal(str(row["acilis"])) if row.get("acilis") is not None else close
    high = Decimal(str(row["yuksek"])) if row.get("yuksek") is not None else close
    low = Decimal(str(row["dusuk"])) if row.get("dusuk") is not None else close
    # `islem_adedi` reads like a trade COUNT and is not one: measured against
    # every enriched session, it lands within 4% of value/close, which is the
    # traded QUANTITY in shares. SASA's was 11.1 BILLION — so writing it to the
    # int32 `trade_count` column overflowed, and because the projection is one
    # executemany, that single value killed the whole batch. Every BIST daily
    # candle stopped being written the first day enrichment produced real
    # numbers, which froze the chart and left every BIST watchlist row at 0.00%.
    #
    # So the two figures go where they mean something: shares in `volume`, the
    # lira they changed hands for in `quote_volume`. TRY is the quote currency
    # of a BIST share, which is exactly what that column is for.
    quantity = Decimal(str(row["islem_adedi"])) if row.get("islem_adedi") is not None else Decimal(0)
    traded_value = Decimal(str(row["hacim"])) if row.get("hacim") is not None else Decimal(0)
    opened = datetime.combine(row["tarih"], _DAY_OPEN, tzinfo=ISTANBUL)
    return {
        "exchange": BIST_EXCHANGE,
        "symbol": row["ticker"],
        "interval": BIST_INTERVAL,
        "open_time": opened,
        "close_time": datetime.combine(row["tarih"], _DAY_CLOSE, tzinfo=ISTANBUL),
        "open": open_,
        # A flat bar can still violate high >= close if the source's own
        # enrichment disagreed with its history; clamped so the table never
        # holds a bar that is impossible on its face.
        "high": max(high, close, open_),
        "low": min(low, close, open_),
        "close": close,
        "volume": quantity,
        "quote_volume": traded_value,
        # The source publishes no trade count at all. Zero rather than a
        # stand-in: a reader that sees a number here would take it for one.
        "trade_count": 0,
    }


def hourly_candles(
    ticker: str,
    bars: list[tuple[datetime, float]],
    *,
    session_opens: dict[date, float] | None = None,
) -> list[dict[str, Any]]:
    """Session hours as candles, with a real open on each.

    The source gives one price per hour — the close. An open, though, does not
    have to be fetched: on a continuously traded book the price a bar opens at
    IS the price the previous bar closed at. So each bar takes the previous
    hour's close, and the first bar of a session takes that day's opening price
    where the daily enrichment has recorded one.

    That gives every bar a real body. High and low stay at the body's extremes,
    because they genuinely are not published per hour: the quote carries the
    DAY's running extremes, so an hour that did not set a new daily high leaves
    its own high unknowable. Widening the bar to guess one would be inventing
    the exact number a reader would trust.
    """
    opens = session_opens or {}
    out: list[dict[str, Any]] = []
    previous_close: float | None = None
    previous_day: date | None = None

    for opened, close in bars:
        day = opened.astimezone(ISTANBUL).date()
        if day != previous_day:
            # First bar of a session: the day's own open if it was captured
            # live, otherwise the bar's close — which leaves it flat rather
            # than carrying yesterday's last price across an overnight gap.
            open_price = opens.get(day, close)
            previous_day = day
        else:
            open_price = previous_close if previous_close is not None else close
        previous_close = close

        open_dec = Decimal(str(open_price))
        close_dec = Decimal(str(close))
        out.append(
            {
                "exchange": BIST_EXCHANGE,
                "symbol": ticker,
                "interval": BIST_HOURLY_INTERVAL,
                "open_time": opened,
                "close_time": opened + timedelta(hours=1) - timedelta(seconds=1),
                "open": open_dec,
                # The body's extremes, not a guess at the hour's range.
                "high": max(open_dec, close_dec),
                "low": min(open_dec, close_dec),
                "close": close_dec,
                "volume": Decimal(0),
                "quote_volume": Decimal(0),
                "trade_count": 0,
            }
        )
    return out


_SESSION_OPENS = text(
    """
    SELECT tarih, acilis
    FROM market_data.bist_daily
    WHERE ticker = :ticker AND tarih >= :since AND acilis IS NOT NULL
    """
)


async def store_hourly(executor: AsyncExecutor, ticker: str, bars: list[tuple[datetime, float]]) -> int:
    """Write settled session hours as candles: real opens, and the lira actually
    traded in the hours a pair of quote samples covers.

    The quote gives cumulative traded VALUE, never a share count, so an hour's
    figure lands in ``quote_volume``. ``volume`` stays zero at this interval —
    the share count is only known per session, and inventing an hourly split of
    it would be indistinguishable from a measured one."""
    if not bars:
        return 0
    earliest = min(t for t, _ in bars)
    since = earliest.astimezone(ISTANBUL).date()
    result = await executor.execute(_SESSION_OPENS, {"ticker": ticker, "since": since})
    opens = {row[0]: float(row[1]) for row in result.fetchall()}
    rows = hourly_candles(ticker, bars, session_opens=opens)

    # Volume, and an extreme for the hours that actually set the day's. Only
    # the hours a sample pair covers are touched; the rest keep their body,
    # which is the honest answer for an hour nothing was published about.
    samples = await repository.fetch_samples_since(executor, ticker=ticker, since=earliest)
    if samples:
        fills = {
            f.hour: f
            for f in intraday.fills_from(
                [
                    intraday.QuoteSample(
                        taken=row["alindi"],
                        cumulative_volume=_num(row["kumulatif_hacim"]),
                        day_high=_num(row["gun_yuksek"]),
                        day_low=_num(row["gun_dusuk"]),
                    )
                    for row in samples
                ]
            )
        }
        rows = [intraday.apply_fill(row, fills[row["open_time"]]) if row["open_time"] in fills else row for row in rows]

    await executor.execute(_PROJECT, rows)
    return len(rows)


_LAST_HOURLY = text(
    """
    SELECT symbol, max(open_time) AS son
    FROM market_data.candles
    WHERE exchange = :exchange AND interval = :interval
    GROUP BY symbol
    """
)


async def last_hourly(executor: AsyncExecutor) -> dict[str, datetime]:
    """Where each ticker's stored hourly series ends, so a refresh asks only
    for what is missing — 629 shares times two years is not a per-cycle ask."""
    result = await executor.execute(_LAST_HOURLY, {"exchange": BIST_EXCHANGE, "interval": BIST_HOURLY_INTERVAL})
    return {row[0]: row[1] for row in result.fetchall()}


async def project(executor: AsyncExecutor) -> int:
    """Publish new and revised sessions as candles. Returns rows written."""
    result = await executor.execute(
        _TO_PROJECT,
        {"exchange": BIST_EXCHANGE, "interval": BIST_INTERVAL, "overlap_days": _OVERLAP_DAYS},
    )
    rows = [to_candle(dict(row._mapping)) for row in result.fetchall()]
    if not rows:
        return 0
    await executor.execute(_PROJECT, rows)
    logger.info("bist_candles_projected", rows=len(rows), symbols=len({r["symbol"] for r in rows}))
    return len(rows)
