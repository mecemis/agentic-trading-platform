"""Market Pulse API — a market-wide overview for the dashboard.

``GET /api/v1/overview`` assembles a few complementary sentiment/regime gauges
from stored data plus the external Crypto Fear & Greed index:

* **Fear & Greed** — alternative.me (cached, fail-soft; the panel renders
  "unavailable" rather than erroring the whole page).
* **Funding** — the latest per-symbol perp funding, aggregated into a
  leverage-tilt gauge (crowded longs pay up).
* **Breadth** — share of the tracked universe up over 24h.
* **Movers** — 24h top gainers / losers.
* **BTC** — last, 24h/7d return, 30d annualised realized volatility.

Same observation-only posture as levels/watchlist: bounded hypertable reads and
one cached external GET, no exchange trading calls, no events.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter
from sqlalchemy import text

from market_data_svc.market_session import build_session_state
from market_data_svc.overview.logic import (
    aggregate_funding,
    build_breadth,
    build_movers,
    parse_fred_daily_csv,
    pct_above_sma,
    pct_change,
    realized_vol_annualized_pct,
)
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/overview", tags=["overview"])

_EXCHANGE = "binance"
_FNG_URL = "https://api.alternative.me/fng/?limit=31"
_FNG_TTL = timedelta(minutes=30)
_FNG_TIMEOUT_S = 6.0
#: In-memory Fear & Greed cache (value, fetched_at). Best-effort; a miss is fine.
_fng_cache: tuple[dict[str, Any], datetime] | None = None

# --- US-equity overview (equities roadmap E2.5) ---
_EQUITY_EXCHANGE = "alpaca"
#: FRED free daily CSV for the CBOE VIX close — the equity F&G analog
#: (key-less; Stooq now fronts a JS proof-of-work and 404s plain clients).
_VIX_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS"
_VIX_TTL = timedelta(minutes=60)
_VIX_TIMEOUT_S = 8.0
#: In-memory VIX cache (value, fetched_at). Best-effort; a miss is fine.
_vix_cache: tuple[dict[str, Any], datetime] | None = None

_SERIES_SQL = """
SELECT symbol, open_time, close
FROM market_data.candles
WHERE exchange = :exchange AND interval = '1h' AND open_time > :since
ORDER BY symbol, open_time ASC
"""

_BTC_SQL = """
SELECT close
FROM market_data.candles
WHERE exchange = :exchange AND symbol = 'BTC-USDT' AND interval = '1h' AND open_time > :since
ORDER BY open_time ASC
"""

_FUNDING_SQL = """
SELECT DISTINCT ON (symbol) symbol, funding_rate
FROM market_data.funding_rates
WHERE exchange = :exchange
ORDER BY symbol, funding_time DESC
"""


def _return_over(series: list[tuple[datetime, float]], *, now: datetime, hours: int) -> float:
    """Percent change from the close ~``hours`` ago to the latest close."""
    if not series:
        return 0.0
    cutoff = now - timedelta(hours=hours)
    past = [close for ts, close in series if ts <= cutoff]
    old = past[-1] if past else series[0][1]
    new = series[-1][1]
    return pct_change(old, new)


async def _fetch_fear_greed() -> dict[str, Any] | None:
    """Latest Fear & Greed value + a 31-point history (cached, fail-soft)."""
    global _fng_cache  # noqa: PLW0603 — module-level TTL cache, service convention
    now = get_clock().now()
    if _fng_cache is not None and now - _fng_cache[1] < _FNG_TTL:
        return _fng_cache[0]
    try:
        async with httpx.AsyncClient(timeout=_FNG_TIMEOUT_S) as client:
            resp = await client.get(_FNG_URL)
            resp.raise_for_status()
            payload = resp.json()
        data = payload.get("data", [])
        if not data:
            return None
        latest = data[0]
        result = {
            "value": int(latest["value"]),
            "classification": latest.get("value_classification"),
            "updated_at": datetime.fromtimestamp(int(latest["timestamp"]), tz=UTC).isoformat(),
            "history": [int(d["value"]) for d in reversed(data)],
        }
        _fng_cache = (result, now)
        return result
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("fear_greed_fetch_failed", error=str(exc))
        return _fng_cache[0] if _fng_cache is not None else None


async def _fetch_vix() -> dict[str, Any] | None:
    """Latest daily VIX close + 31-point history (cached, fail-soft)."""
    global _vix_cache  # noqa: PLW0603 — module-level TTL cache, service convention
    now = get_clock().now()
    if _vix_cache is not None and now - _vix_cache[1] < _VIX_TTL:
        return _vix_cache[0]
    try:
        async with httpx.AsyncClient(timeout=_VIX_TIMEOUT_S) as client:
            resp = await client.get(_VIX_URL)
            resp.raise_for_status()
        result = parse_fred_daily_csv(resp.text)
        if result is None:
            logger.warning("vix_fetch_unparseable", bytes=len(resp.text))
            return _vix_cache[0] if _vix_cache is not None else None
        _vix_cache = (result, now)
        return result
    except httpx.HTTPError as exc:
        logger.warning("vix_fetch_failed", error=str(exc))
        return _vix_cache[0] if _vix_cache is not None else None


_EQUITY_DAILY_SQL = """
SELECT symbol, close
FROM market_data.candles
WHERE exchange = :exchange AND interval = '1d' AND open_time > :since
ORDER BY symbol, open_time ASC
"""


@router.get("/equity", summary="US-equity overview (VIX, session, breadth, trend, movers)")
async def equity_overview() -> dict[str, Any]:
    """Pulse-equity gauges from our own alpaca candles + the external VIX.

    Same observation-only posture as the crypto overview. Movers/breadth
    compare the latest stored 1h close to ~24h of tradable time earlier
    (delayed-by-design feed: readings lag the tape ~16-76 minutes).
    """
    now = get_clock().now()
    async with get_session() as session:
        series_rows = (
            await session.execute(text(_SERIES_SQL), {"exchange": _EQUITY_EXCHANGE, "since": now - timedelta(days=8)})
        ).all()
        daily_rows = (
            await session.execute(
                text(_EQUITY_DAILY_SQL), {"exchange": _EQUITY_EXCHANGE, "since": now - timedelta(days=90)}
            )
        ).all()

    by_symbol: dict[str, list[tuple[datetime, float]]] = {}
    for symbol, open_time, close in series_rows:
        by_symbol.setdefault(symbol, []).append((open_time, float(close)))
    returns_24h = {sym: _return_over(s, now=now, hours=24) for sym, s in by_symbol.items() if len(s) >= 2}

    daily_closes: dict[str, list[float]] = {}
    for symbol, close in daily_rows:
        daily_closes.setdefault(symbol, []).append(float(close))

    return {
        "as_of": now.isoformat(),
        "universe_size": len(by_symbol),
        "session": build_session_state(_EQUITY_EXCHANGE, now),
        "vix": await _fetch_vix(),
        "breadth": build_breadth(returns_24h),
        "trend": {
            "sma20": pct_above_sma(daily_closes, 20),
            "sma50": pct_above_sma(daily_closes, 50),
        },
        "movers": build_movers(returns_24h),
    }


@router.get("", summary="Market-wide overview (Fear & Greed, funding, breadth, movers, BTC)")
async def market_overview() -> dict[str, Any]:
    now = get_clock().now()
    async with get_session() as session:
        series_rows = (
            await session.execute(text(_SERIES_SQL), {"exchange": _EXCHANGE, "since": now - timedelta(days=8)})
        ).all()
        btc_rows = (
            await session.execute(text(_BTC_SQL), {"exchange": _EXCHANGE, "since": now - timedelta(days=31)})
        ).all()
        funding_rows = (await session.execute(text(_FUNDING_SQL), {"exchange": _EXCHANGE})).all()

    # Group hourly closes per symbol (already ordered by symbol, open_time).
    by_symbol: dict[str, list[tuple[datetime, float]]] = {}
    for symbol, open_time, close in series_rows:
        by_symbol.setdefault(symbol, []).append((open_time, float(close)))

    returns_24h = {sym: _return_over(s, now=now, hours=24) for sym, s in by_symbol.items() if len(s) >= 2}
    returns_7d = {sym: _return_over(s, now=now, hours=24 * 7) for sym, s in by_symbol.items() if len(s) >= 2}

    btc_closes = [float(r[0]) for r in btc_rows]
    btc = {
        "last": round(btc_closes[-1], 2) if btc_closes else None,
        "ret_24h": round(returns_24h.get("BTC-USDT", 0.0), 2),
        "ret_7d": round(returns_7d.get("BTC-USDT", 0.0), 2),
        "realized_vol_30d_pct": round(realized_vol_annualized_pct(btc_closes), 1),
    }

    fear_greed = await _fetch_fear_greed()

    return {
        "as_of": now.isoformat(),
        "universe_size": len(by_symbol),
        "fear_greed": fear_greed,
        "funding": aggregate_funding([(sym, float(rate)) for sym, rate in funding_rows]),
        "breadth": build_breadth(returns_24h),
        "movers": build_movers(returns_24h),
        "btc": btc,
    }
