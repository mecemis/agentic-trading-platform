"""Instrument-registry seeding (equities roadmap E1.4, decision D3).

Populates ``market_data.instruments`` at service startup:

* **Equity universe** — the configured Alpaca symbols become
  ``('alpaca', <ticker>, 'us_equity', 'USD')`` rows. NATS-unsafe tickers
  (dots/dashes, decision D6) are skipped with a warning, mirroring the
  bars adapter.
* **Opportunistic crypto adoption** — every (exchange, symbol) with a
  candle stored in the recent window becomes a ``crypto_perp`` row
  (``crypto_spot`` for the spot feed), with the quote currency derived
  from the dashed symbol and ``first_available_at`` = earliest candle
  inside the window. Mock/testnet feeds are never adopted — the registry
  describes tradeable instruments, not test fixtures.

Idempotent by construction: every insert is ``ON CONFLICT ON CONSTRAINT
uq_instrument DO NOTHING``, so operator edits (deactivations, metadata)
are never overwritten and re-running at every boot is free. Failures are
the caller's to swallow — seeding must never block ingestion.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import bindparam, text

from market_data_svc.adapters.alpaca import _is_nats_safe_symbol
from market_data_svc.candle_query import AsyncExecutor
from platform_observability import get_logger

logger = get_logger(__name__)

EQUITY_EXCHANGE = "alpaca"

#: Feeds whose candles must never appear in the instrument registry.
#: `alpaca_adj` holds split/dividend-ADJUSTED research bars (E3.4) — data,
#: not a venue; adopting it would mint phantom crypto_perp instruments.
_NON_TRADEABLE_EXCHANGES = ("mock", "binance-testnet", EQUITY_EXCHANGE, "alpaca_adj")

#: Candle recency window for crypto adoption. Wide enough to cover every
#: actively-polled pair (and recently-touched research backfills) while
#: keeping the group-by inside recent hypertable chunks.
_ADOPTION_WINDOW = timedelta(days=90)

_EQUITY_INSERT_SQL = """
INSERT INTO market_data.instruments (exchange, symbol, asset_class, currency)
VALUES (:exchange, :symbol, 'us_equity', 'USD')
ON CONFLICT ON CONSTRAINT uq_instrument DO NOTHING
"""

#: Spot candles are stored under a dedicated exchange value; everything
#: else non-excluded is a USDT-M perp feed. Quote currency = the dashed
#: symbol's suffix (BTC-USDT -> USDT); flat symbols default to USDT.
_CRYPTO_ADOPT_SQL = """
INSERT INTO market_data.instruments (exchange, symbol, asset_class, currency, first_available_at)
SELECT
    c.exchange,
    c.symbol,
    CASE WHEN c.exchange = 'binance_spot' THEN 'crypto_spot' ELSE 'crypto_perp' END,
    CASE WHEN position('-' in c.symbol) > 0 THEN split_part(c.symbol, '-', 2) ELSE 'USDT' END,
    MIN(c.open_time)
FROM market_data.candles c
WHERE c.exchange NOT IN :excluded
  AND c.open_time > :since
GROUP BY c.exchange, c.symbol
ON CONFLICT ON CONSTRAINT uq_instrument DO NOTHING
"""


@dataclass(frozen=True)
class SeedCounts:
    """Rows newly inserted by one seeding pass (conflicts don't count)."""

    equities_inserted: int
    crypto_adopted: int


def equity_universe_rows(symbols: list[str]) -> list[dict[str, str]]:
    """Insert params for the configured equity universe (NATS-safe only)."""
    rows: list[dict[str, str]] = []
    for symbol in symbols:
        if not _is_nats_safe_symbol(symbol):
            logger.warning("instrument_seed_symbol_skipped", symbol=symbol, reason="not NATS-subject-safe (D6)")
            continue
        rows.append({"exchange": EQUITY_EXCHANGE, "symbol": symbol})
    return rows


async def seed_instruments(executor: AsyncExecutor, *, equity_symbols: list[str], now: datetime) -> SeedCounts:
    """Upsert the equity universe + adopt recently-active crypto pairs."""
    equities_inserted = 0
    for params in equity_universe_rows(equity_symbols):
        result = await executor.execute(text(_EQUITY_INSERT_SQL), params)
        equities_inserted += max(result.rowcount, 0)

    adopt_result = await executor.execute(
        text(_CRYPTO_ADOPT_SQL).bindparams(bindparam("excluded", expanding=True)),
        {"since": now - _ADOPTION_WINDOW, "excluded": list(_NON_TRADEABLE_EXCHANGES)},
    )
    return SeedCounts(
        equities_inserted=equities_inserted,
        crypto_adopted=max(adopt_result.rowcount, 0),
    )
