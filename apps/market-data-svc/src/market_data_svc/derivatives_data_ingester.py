"""Continuous open-interest, positioning and taker-flow ingestion for perps.

Why this module exists: ``market_data.derivatives_metrics`` (OI + positioning)
and ``market_data.kline_taker_flow`` (CVD) were populated by one-shot backfill
scripts (``scripts/backfill_derivatives_metrics.py`` /
``backfill_kline_taker_flow.py``) with no live updater, so they went stale the
moment the backfill finished. market-data-svc streams perp candles + funding but
nothing kept OI/CVD current. This ingester closes that gap — the same
always-up, pm2-supervised pattern as ``FundingRateIngester``.

Design:
    - Single asyncio task per ``MarketDataService`` lifecycle.
    - Every ``poll_interval_s`` (default 300s = 5 min — OI is published in 5-min
      buckets, so a faster poll returns identical data) it refreshes the core
      symbols, and every ``extended_every_n_cycles`` it also sweeps the wider
      liquidity-ranked universe.
    - Fetching the last N points each cycle naturally fills the just-closed bar
      AND self-heals small gaps (an always-up service never has large gaps; for
      a long outage, the Vision backfill scripts handle deep history).
    - Idempotent; duplicate polls are no-ops.
    - Never raises out of the loop: per-symbol, per-feed try/except; errors are
      logged + the loop continues. Uses the platform clock for sleeps.

**Two-tier universe (2026-08, Squeeze Radar).** The ingester used to poll one
static list of 8 majors. A squeeze scanner needs ~120 symbols, because squeezes
happen in mid-caps, so the symbol set is now: a *core* tier polled every cycle
(the majors the capital path cares about, where freshness is load-bearing) plus
an *extended* tier refreshed from ``perp_universe`` and polled on a slower
multiple. Two shapes of cost forced this split — the ``/futures/data/*`` family
is capped at 1000 requests per 5 minutes per IP, and this ingester now issues
five of them per symbol.

**Positioning columns are populated live (2026-08).** They used to be left NULL
for live rows ("low-value, would need extra endpoints") while the Vision
backfill carried them historically — which meant every positioning feature went
blind at the backfill edge. The four ratio endpoints are now polled and merged
into the same 5-minute rows as OI, in ONE upsert per symbol rather than five.

The merge preserves existing values (``COALESCE(existing, excluded)``): Vision
is the authority for history, the API only fills gaps forward. A re-poll can
never overwrite a backfilled row with a live re-derivation.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import text

from market_data_svc.perp_universe import fetch_perp_universe
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = get_logger(__name__)

_BINANCE_FAPI_DEFAULT = "https://fapi.binance.com"
_OI_HIST_PATH = "/futures/data/openInterestHist"
_KLINES_PATH = "/fapi/v1/klines"
_TAKER_INTERVAL = "1h"

#: futures-data ratio endpoints → the derivatives_metrics column each fills, and
#: the response field carrying the value. The column mapping mirrors what
#: ``scripts/backfill_derivatives_metrics.py`` writes from the Vision archive
#: (count_toptrader→account, sum_toptrader→position, count_long_short→global,
#: sum_taker_vol→taker); getting it wrong would splice two different series into
#: one column at the backfill edge, which no downstream check would catch.
_RATIO_FEEDS: tuple[tuple[str, str, str], ...] = (
    ("/futures/data/topLongShortAccountRatio", "toptrader_ls_account", "longShortRatio"),
    ("/futures/data/topLongShortPositionRatio", "toptrader_ls_position", "longShortRatio"),
    ("/futures/data/globalLongShortAccountRatio", "global_ls_account", "longShortRatio"),
    ("/futures/data/takerlongshortRatio", "taker_ls_vol_ratio", "buySellRatio"),
)

_METRIC_COLUMNS: tuple[str, ...] = (
    "oi_base",
    "oi_usd",
    "circulating_supply",
    "toptrader_ls_account",
    "toptrader_ls_position",
    "global_ls_account",
    "taker_ls_vol_ratio",
)

_METRICS_UPSERT_SQL = text(
    """
    INSERT INTO market_data.derivatives_metrics
        (exchange, symbol, ts, oi_base, oi_usd, circulating_supply,
         toptrader_ls_account, toptrader_ls_position, global_ls_account, taker_ls_vol_ratio)
    VALUES (:exchange, :symbol, TO_TIMESTAMP(:ts_ms / 1000.0) AT TIME ZONE 'UTC',
            :oi_base, :oi_usd, :circulating_supply,
            :toptrader_ls_account, :toptrader_ls_position, :global_ls_account, :taker_ls_vol_ratio)
    ON CONFLICT (exchange, symbol, ts) DO UPDATE SET
        oi_base = COALESCE(derivatives_metrics.oi_base, EXCLUDED.oi_base),
        oi_usd = COALESCE(derivatives_metrics.oi_usd, EXCLUDED.oi_usd),
        circulating_supply = COALESCE(derivatives_metrics.circulating_supply, EXCLUDED.circulating_supply),
        toptrader_ls_account = COALESCE(derivatives_metrics.toptrader_ls_account, EXCLUDED.toptrader_ls_account),
        toptrader_ls_position = COALESCE(derivatives_metrics.toptrader_ls_position, EXCLUDED.toptrader_ls_position),
        global_ls_account = COALESCE(derivatives_metrics.global_ls_account, EXCLUDED.global_ls_account),
        taker_ls_vol_ratio = COALESCE(derivatives_metrics.taker_ls_vol_ratio, EXCLUDED.taker_ls_vol_ratio)
    """
)

#: The taker-flow request already returns full OHLCV for every tracked symbol —
#: it was being parsed for columns 9/10 and the rest discarded. Persisting the
#: candle costs ZERO extra API calls and is what keeps the wide scan universe
#: scoreable: the live candle poller only tracks ~10 symbols, so without this
#: the other ~113 would have open interest and positioning but no price history,
#: and the scorer would skip them forever.
#:
#: Deliberately does NOT publish a NATS candle.closed event. The live poller owns
#: that path and the signal chain is sized for its ~10 symbols; flooding it with
#: 120 more would put symbols nobody trades in front of every strategy consumer.
#: The squeeze scanner reads the table, not the bus.
_CANDLE_UPSERT_SQL = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count, created_at)
    VALUES
        (:exchange, :symbol, :interval,
         TO_TIMESTAMP(:open_ms / 1000.0) AT TIME ZONE 'UTC',
         TO_TIMESTAMP(:close_ms / 1000.0) AT TIME ZONE 'UTC',
         :open, :high, :low, :close, :volume, :quote_volume, :trade_count, NOW())
    ON CONFLICT (exchange, symbol, interval, open_time) DO NOTHING
    """
)

_TAKER_UPSERT_SQL = text(
    """
    INSERT INTO market_data.kline_taker_flow (exchange, symbol, interval, open_time, taker_buy_base, taker_buy_quote)
    VALUES (:exchange, :symbol, :interval, TO_TIMESTAMP(:open_ms / 1000.0) AT TIME ZONE 'UTC',
            :taker_buy_base, :taker_buy_quote)
    ON CONFLICT (exchange, symbol, interval, open_time) DO NOTHING
    """
)


def _to_binance_symbol(symbol: str) -> str:
    """BTC-USDT -> BTCUSDT."""
    return symbol.replace("-", "")


def _decimal_or_none(value: Any) -> Decimal | None:
    """Best-effort Decimal. None for missing/garbage rather than raising."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation):
        return None


def _parse_oi_snapshot(raw: dict[str, Any], *, symbol: str, exchange: str) -> dict[str, Any]:
    """Map one ``/futures/data/openInterestHist`` row to UPSERT params."""
    return {
        "exchange": exchange,
        "symbol": symbol,
        "ts_ms": int(raw["timestamp"]),
        "oi_base": Decimal(str(raw["sumOpenInterest"])),
        "oi_usd": Decimal(str(raw["sumOpenInterestValue"])),
        "circulating_supply": _decimal_or_none(raw.get("CMCCirculatingSupply")),
    }


def merge_metric_rows(
    feeds: dict[str, list[dict[str, Any]]],
    *,
    symbol: str,
    exchange: str,
) -> list[dict[str, Any]]:
    """Merge per-endpoint responses into one row per 5-minute timestamp.

    ``feeds`` maps a column name to that endpoint's raw rows, plus the special
    key ``"oi"`` for the open-interest response (which fills three columns).

    Endpoints do not always agree on which buckets they have — a new listing may
    have OI before it has a top-trader ratio — so this is a full outer join on
    the timestamp, with missing columns left as None for the upsert's COALESCE
    to skip. Emitting a row per timestamp seen by *any* feed is what lets the
    positioning columns backfill onto rows OI created earlier.
    """
    by_ts: dict[int, dict[str, Any]] = {}

    def _slot(ts_ms: int) -> dict[str, Any]:
        row = by_ts.get(ts_ms)
        if row is None:
            row = {"exchange": exchange, "symbol": symbol, "ts_ms": ts_ms}
            row.update(dict.fromkeys(_METRIC_COLUMNS))
            by_ts[ts_ms] = row
        return row

    for raw in feeds.get("oi", []):
        try:
            parsed = _parse_oi_snapshot(raw, symbol=symbol, exchange=exchange)
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        slot = _slot(parsed["ts_ms"])
        slot["oi_base"] = parsed["oi_base"]
        slot["oi_usd"] = parsed["oi_usd"]
        slot["circulating_supply"] = parsed["circulating_supply"]

    for _path, column, field in _RATIO_FEEDS:
        for raw in feeds.get(column, []):
            if not isinstance(raw, dict):
                continue
            try:
                ts_ms = int(raw["timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            value = _decimal_or_none(raw.get(field))
            if value is None:
                continue
            _slot(ts_ms)[column] = value

    return [by_ts[ts] for ts in sorted(by_ts)]


def _parse_taker_kline(row: list[Any], *, symbol: str, exchange: str, interval: str) -> dict[str, Any]:
    """Map one ``/fapi/v1/klines`` row to taker-flow UPSERT params.

    Kline columns: [open_time, o, h, l, c, volume, close_time, quote_volume,
    count, taker_buy_volume(9), taker_buy_quote_volume(10), ignore].
    """
    return {
        "exchange": exchange,
        "symbol": symbol,
        "interval": interval,
        "open_ms": int(row[0]),
        "taker_buy_base": Decimal(str(row[9])),
        "taker_buy_quote": Decimal(str(row[10])),
    }


def _parse_candle_kline(row: list[Any], *, symbol: str, exchange: str, interval: str) -> dict[str, Any]:
    """Map the SAME ``/fapi/v1/klines`` row to a candle UPSERT.

    Same response, same request — the OHLCV half was simply being thrown away.
    """
    return {
        "exchange": exchange,
        "symbol": symbol,
        "interval": interval,
        "open_ms": int(row[0]),
        "close_ms": int(row[6]),
        "open": Decimal(str(row[1])),
        "high": Decimal(str(row[2])),
        "low": Decimal(str(row[3])),
        "close": Decimal(str(row[4])),
        "volume": Decimal(str(row[5])),
        "quote_volume": Decimal(str(row[7])),
        "trade_count": int(row[8]),
    }


class DerivativesDataIngester:
    """Polls Binance for OI, positioning and taker flow; UPSERTs both tables."""

    def __init__(
        self,
        *,
        symbols: Iterable[str],
        exchange: str = "binance",
        binance_base_url: str = _BINANCE_FAPI_DEFAULT,
        poll_interval_s: float = 300.0,
        request_timeout_s: float = 10.0,
        oi_limit: int = 30,
        taker_kline_limit: int = 5,
        universe_enabled: bool = False,
        universe_limit: int = 120,
        universe_refresh_interval_s: float = 86_400.0,
        extended_every_n_cycles: int = 3,
        max_concurrency: int = 5,
        positioning_enabled: bool = True,
        persist_candles: bool = True,
    ) -> None:
        self._core_symbols = list(symbols)
        self._extended_symbols: list[str] = []
        self._exchange = exchange
        self._base_url = binance_base_url
        self._poll_interval_s = poll_interval_s
        self._request_timeout_s = request_timeout_s
        self._oi_limit = oi_limit
        self._taker_kline_limit = taker_kline_limit
        self._universe_enabled = universe_enabled
        self._universe_limit = universe_limit
        self._universe_refresh_interval_s = universe_refresh_interval_s
        self._extended_every_n_cycles = max(1, extended_every_n_cycles)
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._positioning_enabled = positioning_enabled
        self._persist_candles = persist_candles
        self._cycle = 0
        self._last_universe_refresh: float | None = None
        self._task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def universe_ready(self) -> bool:
        """True once ``tracked_symbols`` reflects the full scan universe.

        Consumers that size their work off the universe (the squeeze sweep, the
        liquidation subscription) start at the same moment this ingester does,
        and its first poll takes tens of seconds. Without this they would run
        once against the 8-symbol core and then not run again for an hour.
        """
        return not self._universe_enabled or self._last_universe_refresh is not None

    @property
    def tracked_symbols(self) -> list[str]:
        """Core plus extended, de-duplicated, core first."""
        seen = set(self._core_symbols)
        return self._core_symbols + [s for s in self._extended_symbols if s not in seen]

    async def start(self) -> None:
        if self._running:
            logger.warning("derivatives_data_ingester_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._poll_loop(), name="derivatives-data-ingester")
        logger.info(
            "derivatives_data_ingester_started",
            core_symbols=len(self._core_symbols),
            universe_enabled=self._universe_enabled,
            universe_limit=self._universe_limit if self._universe_enabled else 0,
            poll_interval_s=self._poll_interval_s,
        )

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — shutdown swallow
                pass
            self._task = None
        logger.info("derivatives_data_ingester_stopped")

    async def _poll_loop(self) -> None:
        clock = get_clock()
        try:
            while self._running:
                await self._poll_once()
                await clock.sleep(self._poll_interval_s)
        except asyncio.CancelledError:
            logger.debug("derivatives_data_poll_cancelled")
        except Exception:
            logger.exception("derivatives_data_poll_loop_error")

    def _due_for_universe_refresh(self, now_monotonic: float) -> bool:
        if not self._universe_enabled:
            return False
        if self._last_universe_refresh is None:
            return True
        return now_monotonic - self._last_universe_refresh >= self._universe_refresh_interval_s

    def _symbols_for_cycle(self) -> list[str]:
        """Core every cycle; the extended tier only on its slower multiple."""
        if self._cycle % self._extended_every_n_cycles == 0:
            return self.tracked_symbols
        return list(self._core_symbols)

    async def _poll_once(self) -> None:
        """One cycle. Per-symbol/per-feed isolation; bounded concurrency."""
        loop_now = asyncio.get_running_loop().time()
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._request_timeout_s) as client:
            if self._due_for_universe_refresh(loop_now):
                universe = await fetch_perp_universe(client, limit=self._universe_limit)
                if universe is None:
                    # Venue call failed — keep the universe we already have and
                    # retry next cycle rather than collapsing the scan surface.
                    logger.warning("perp_universe_fetch_failed", kept=len(self._extended_symbols))
                else:
                    self._extended_symbols = universe
                    self._last_universe_refresh = loop_now
                    logger.info("perp_universe_refreshed", selected=len(universe))

            symbols = self._symbols_for_cycle()
            results = await asyncio.gather(
                *(self._ingest_symbol(client, symbol=symbol) for symbol in symbols),
                return_exceptions=True,
            )

        metric_rows = 0
        taker_rows = 0
        failures = 0
        for result in results:
            if isinstance(result, BaseException):
                failures += 1
                continue
            metric_rows += result[0]
            taker_rows += result[1]

        self._cycle += 1
        if metric_rows or taker_rows or failures:
            logger.info(
                "derivatives_data_persisted",
                symbols=len(symbols),
                metric_rows=metric_rows,
                taker_rows=taker_rows,
                failures=failures,
            )

    async def _ingest_symbol(self, client: httpx.AsyncClient, *, symbol: str) -> tuple[int, int]:
        """Fetch every feed for one symbol and write it. Returns (metric, taker) rows."""
        async with self._semaphore:
            metric_rows = await self._ingest_metrics(client, symbol=symbol)
            taker_rows = await self._ingest_taker(client, symbol=symbol)
        return metric_rows, taker_rows

    async def _fetch_rows(self, client: httpx.AsyncClient, path: str, params: dict[str, Any]) -> list[Any]:
        """GET a futures-data endpoint, returning [] on any failure."""
        try:
            resp = await client.get(path, params=params)
            resp.raise_for_status()
            rows = resp.json()
        except httpx.HTTPError as exc:
            logger.warning("derivatives_feed_fetch_failed", path=path, symbol=params.get("symbol"), error=str(exc))
            return []
        return rows if isinstance(rows, list) else []

    async def _ingest_metrics(self, client: httpx.AsyncClient, *, symbol: str) -> int:
        """Fetch OI + positioning ratios for one symbol and merge-upsert them."""
        binance_symbol = _to_binance_symbol(symbol)
        params = {"symbol": binance_symbol, "period": "5m", "limit": self._oi_limit}

        feeds: dict[str, list[dict[str, Any]]] = {"oi": await self._fetch_rows(client, _OI_HIST_PATH, dict(params))}
        if self._positioning_enabled:
            for path, column, _field in _RATIO_FEEDS:
                feeds[column] = await self._fetch_rows(client, path, dict(params))

        rows = merge_metric_rows(feeds, symbol=symbol, exchange=self._exchange)
        if not rows:
            return 0
        try:
            async with get_session() as session:
                await session.execute(_METRICS_UPSERT_SQL, rows)
                await session.commit()
        except Exception:
            logger.exception("derivatives_metrics_persist_error", symbol=symbol)
            return 0
        return len(rows)

    async def _ingest_taker(self, client: httpx.AsyncClient, *, symbol: str) -> int:
        """Fetch + UPSERT recent taker-flow klines for one symbol."""
        rows = await self._fetch_rows(
            client,
            _KLINES_PATH,
            {
                "symbol": _to_binance_symbol(symbol),
                "interval": _TAKER_INTERVAL,
                "limit": self._taker_kline_limit,
            },
        )
        if not rows:
            return 0

        now_ms = int(get_clock().now().timestamp() * 1000)
        params: list[dict[str, Any]] = []
        candles: list[dict[str, Any]] = []
        for row in rows:
            try:
                # Drop the still-open candle (close_time > now). The rule has to
                # cover BOTH writes, or the candle table gets a partial bar that
                # every later read treats as final.
                if int(row[6]) > now_ms:
                    continue
                params.append(_parse_taker_kline(row, symbol=symbol, exchange=self._exchange, interval=_TAKER_INTERVAL))
                if self._persist_candles:
                    candles.append(
                        _parse_candle_kline(row, symbol=symbol, exchange=self._exchange, interval=_TAKER_INTERVAL)
                    )
            except (IndexError, KeyError, TypeError, ValueError, InvalidOperation):
                continue
        if not params:
            return 0
        try:
            async with get_session() as session:
                await session.execute(_TAKER_UPSERT_SQL, params)
                if candles:
                    await session.execute(_CANDLE_UPSERT_SQL, candles)
                await session.commit()
        except Exception:
            logger.exception("derivatives_taker_persist_error", symbol=symbol)
            return 0
        return len(params)
