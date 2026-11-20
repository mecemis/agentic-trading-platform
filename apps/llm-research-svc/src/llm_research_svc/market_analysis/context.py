"""Context gathering for the per-pair analysis: candles + levels + news.

One bounded read of 1h candles from ``market_data.candles`` (exchange-pinned,
same convention as the news calibration reader) is aggregated in-process into
1h/4h/1d timeframe facts — mirroring how market-data-svc itself serves 4h/1d
(native rows for those intervals are stale one-shot backfills). Computed S/R
levels come from market-data-svc ``GET /api/v1/levels`` over HTTP so the AI
reasons about exactly the numbers the chart shows; recent per-asset headlines
come from the news store. Levels and news are best-effort context — their
absence degrades the prompt, never the request.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.news.store import PostgresNewsStore
from platform_config import get_clock
from platform_models import EQUITY_EXCHANGES
from platform_observability import get_logger

logger = get_logger(__name__)

#: 1h source rows per fetch: 744h = 31 days — a 30d change needs a bar strictly
#: older than 30 days, plus daily aggregation and warm indicator windows,
#: without an unbounded scan.
SOURCE_HOURS = 744
#: Equity venues stop printing bars outside sessions, so the newest bar can
#: already be ~3 days old (long weekend). Widen their window by that much so
#: a 30d change still resolves on a Sunday instead of degrading to n/a.
EQUITY_SOURCE_HOURS = SOURCE_HOURS + 96
#: Below this many 1h candles the pair has no analyzable history.
MIN_SOURCE_CANDLES = 60
_LEVELS_TIMEOUT_S = 10.0
_NEWS_LIMIT = 8

_CANDLES_SQL = """
SELECT open_time, open, high, low, close, volume
FROM market_data.candles
WHERE symbol = :symbol
  AND exchange = :exchange
  AND interval = '1h'
  AND open_time >= :since
ORDER BY open_time ASC
"""


@dataclass(frozen=True)
class Bar:
    """One OHLCV bar (floats; ascending open_time at the sequence level)."""

    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class TimeframeFacts:
    """Compact indicator read of one timeframe."""

    interval: str
    bars: int
    last_close: float
    change_pct: float | None
    range_high: float
    range_low: float
    atr14: float | None
    rsi14: float | None
    ema20: float | None
    ema50: float | None


@dataclass(frozen=True)
class PairContext:
    """Everything the analyzer feeds into the prompt for one pair."""

    symbol: str
    exchange: str
    base_asset: str
    generated_at: datetime
    last_close: float
    change_24h_pct: float | None
    change_7d_pct: float | None
    change_30d_pct: float | None
    timeframes: tuple[TimeframeFacts, ...]
    #: market-data-svc /api/v1/levels payload; None when unavailable.
    levels: dict[str, Any] | None
    #: Recent per-asset headlines (title/publisher/published_at/relevance).
    articles: tuple[dict[str, Any], ...]


# --- stdlib indicator helpers (same math as market-data levels/logic) -------


def ema_last(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    ema = sum(values[:period]) / period
    k = 2.0 / (period + 1)
    for value in values[period:]:
        ema = value * k + ema * (1.0 - k)
    return ema


def rsi_last(values: list[float], period: int = 14) -> float | None:
    if len(values) < period + 1:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for prev, cur in zip(values, values[1:], strict=False):
        delta = cur - prev
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:], strict=True):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0.0:
        return 50.0 if avg_gain == 0.0 else 100.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def atr_last(bars: list[Bar], period: int = 14) -> float | None:
    if len(bars) < period + 1:
        return None
    true_ranges: list[float] = []
    for prev, cur in zip(bars, bars[1:], strict=False):
        true_ranges.append(max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close)))
    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def _bucket_start(moment: datetime, hours: int) -> datetime:
    day_start = datetime(moment.year, moment.month, moment.day, tzinfo=UTC)
    if hours >= 24:
        return day_start
    bucket_hour = (moment.hour // hours) * hours
    return day_start + timedelta(hours=bucket_hour)


def aggregate_bars(hour_bars: list[Bar], *, hours: int) -> list[Bar]:
    """Roll 1h bars up into ``hours``-wide bars (UTC-aligned buckets)."""
    buckets: list[Bar] = []
    current: list[Bar] = []
    current_start: datetime | None = None
    for bar in hour_bars:
        start = _bucket_start(bar.open_time.astimezone(UTC), hours)
        if start != current_start:
            if current and current_start is not None:
                buckets.append(_merge(current, current_start))
            current = [bar]
            current_start = start
        else:
            current.append(bar)
    if current and current_start is not None:
        buckets.append(_merge(current, current_start))
    return buckets


def _merge(bars: list[Bar], start: datetime) -> Bar:
    return Bar(
        open_time=start,
        open=bars[0].open,
        high=max(b.high for b in bars),
        low=min(b.low for b in bars),
        close=bars[-1].close,
        volume=sum(b.volume for b in bars),
    )


def _change_pct(closes: list[float], bars_back: int) -> float | None:
    if len(closes) <= bars_back:
        return None
    past = closes[-1 - bars_back]
    if past == 0.0:
        return None
    return (closes[-1] - past) / past * 100.0


def change_pct_over(bars: list[Bar], *, hours_back: int) -> float | None:
    """Change from the newest bar back to the last bar ``hours_back`` older.

    Anchored on elapsed time, not bar count: crypto bars are contiguous so
    this equals "N bars back", but equity bars only exist during sessions —
    24 bars back is ~1.5 trading days, which would render a headline "24h"
    number that is not 24h. Returns None when history does not reach back
    that far.
    """
    if not bars:
        return None
    latest = bars[-1]
    cutoff = latest.open_time - timedelta(hours=hours_back)
    past: Bar | None = None
    for bar in bars:
        if bar.open_time <= cutoff:
            past = bar
        else:
            break
    if past is None or past.close == 0.0:
        return None
    return (latest.close - past.close) / past.close * 100.0


def timeframe_facts(bars: list[Bar], *, interval: str, change_bars: int) -> TimeframeFacts:
    closes = [b.close for b in bars]
    return TimeframeFacts(
        interval=interval,
        bars=len(bars),
        last_close=closes[-1],
        change_pct=_change_pct(closes, change_bars),
        range_high=max(b.high for b in bars),
        range_low=min(b.low for b in bars),
        atr14=atr_last(bars),
        rsi14=rsi_last(closes),
        ema20=ema_last(closes, 20),
        ema50=ema_last(closes, 50),
    )


class PairContextError(ValueError):
    """The pair has no analyzable candle history (maps to HTTP 404)."""


class PairContextBuilder:
    """Gathers candles (DB), levels (HTTP) and news (DB) for one pair."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        news_store: PostgresNewsStore,
        market_data_url: str,
        news_limit: int = _NEWS_LIMIT,
    ) -> None:
        self._session_factory = session_factory
        self._news_store = news_store
        self._market_data_url = market_data_url.rstrip("/")
        self._news_limit = news_limit

    async def build(self, *, symbol: str, exchange: str, interval: str) -> PairContext:
        now = get_clock().now()
        hour_bars = await self._fetch_hour_bars(symbol=symbol, exchange=exchange, now=now)
        if len(hour_bars) < MIN_SOURCE_CANDLES:
            raise PairContextError(
                f"no analyzable candle history for {symbol} on {exchange} "
                f"(need {MIN_SOURCE_CANDLES}+ 1h candles, found {len(hour_bars)})"
            )

        closes_1h = [b.close for b in hour_bars]
        bars_4h = aggregate_bars(hour_bars, hours=4)
        bars_1d = aggregate_bars(hour_bars, hours=24)
        timeframes = (
            timeframe_facts(hour_bars[-168:], interval="1h", change_bars=24),
            timeframe_facts(bars_4h, interval="4h", change_bars=42),  # ~7d
            timeframe_facts(bars_1d, interval="1d", change_bars=30),
        )

        levels = await self._fetch_levels(symbol=symbol, exchange=exchange, interval=interval)
        articles = await self._fetch_articles(symbol)

        return PairContext(
            symbol=symbol,
            exchange=exchange,
            base_asset=symbol.split("-")[0],
            generated_at=now,
            last_close=closes_1h[-1],
            change_24h_pct=change_pct_over(hour_bars, hours_back=24),
            change_7d_pct=change_pct_over(hour_bars, hours_back=24 * 7),
            change_30d_pct=change_pct_over(hour_bars, hours_back=24 * 30),
            timeframes=timeframes,
            levels=levels,
            articles=tuple(articles),
        )

    async def _fetch_hour_bars(self, *, symbol: str, exchange: str, now: datetime) -> list[Bar]:
        hours = EQUITY_SOURCE_HOURS if exchange in EQUITY_EXCHANGES else SOURCE_HOURS
        since = now - timedelta(hours=hours)
        async with self._session_factory() as session:
            result = await session.execute(text(_CANDLES_SQL), {"symbol": symbol, "exchange": exchange, "since": since})
            rows = result.all()
        return [
            Bar(
                open_time=row[0],
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
            for row in rows
        ]

    async def _fetch_levels(self, *, symbol: str, exchange: str, interval: str) -> dict[str, Any] | None:
        """Same computed levels the chart shows; best-effort context."""
        url = f"{self._market_data_url}/api/v1/levels"
        params = {"symbol": symbol, "exchange": exchange, "interval": interval}
        try:
            async with httpx.AsyncClient(timeout=_LEVELS_TIMEOUT_S) as client:
                response = await client.get(url, params=params)
            if response.status_code != 200:
                logger.warning("market_analysis_levels_unavailable", symbol=symbol, status=response.status_code)
                return None
            payload: dict[str, Any] = response.json()
            return payload
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("market_analysis_levels_fetch_failed", symbol=symbol, error=str(exc))
            return None

    async def _fetch_articles(self, symbol: str) -> list[dict[str, Any]]:
        """Recent headlines mapped to the pair's base asset; best-effort context."""
        base = symbol.split("-")[0]
        try:
            return await self._news_store.list_articles(
                asset=base, include_broad=True, limit=self._news_limit, before=None
            )
        except Exception as exc:  # noqa: BLE001 — news is optional context, never a failure
            logger.warning("market_analysis_news_fetch_failed", symbol=symbol, error=str(exc))
            return []
