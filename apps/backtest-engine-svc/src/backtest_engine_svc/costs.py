"""Per-venue backtest cost presets (equities roadmap E3.3).

The engine's defaults model Binance USDT-M perp retail costs
(``BacktestConfig``: fee 10 bps + slippage 5 bps per side). US large-cap
equities on a $0-commission broker are an order of magnitude cheaper —
running equity backtests under crypto costs would kill viable daily
strategies at the H0 structural-cost gate for the wrong reason.

Equity per-side derivation (2026 fee schedules, liquid large caps):

* Commission: $0 (Alpaca).
* SEC section 31 fee: ~$27.80 per $1M of SELL notional ≈ 0.278 bps,
  sell side only ⇒ ~0.14 bps averaged per side.
* FINRA TAF: $0.000166/share sold, capped $8.30 — ≈ 0.005 bps on a
  $300 large cap ⇒ negligible at our universe's price range.
* Half-spread + impact: liquid large caps quote ~1 cent on $100–600
  (0.02–0.1 bps) but marketable orders pay drift/impact in practice;
  1.5 bps is a deliberately conservative allowance for market orders
  at daily-close/open auctions.

Round trip ≈ 2 × (0.15 + 1.5) = 3.3 bps — vs the crypto default 30 bps.
H0 feasibility inputs for equity families must use these numbers.
"""

from __future__ import annotations

from platform_models import EQUITY_EXCHANGES

#: Sell-side regulatory fees averaged per side, rounded conservatively.
EQUITY_FEE_RATE_BPS = 0.15
#: Half-spread + impact allowance for marketable orders in liquid names.
EQUITY_SLIPPAGE_BPS = 1.5

#: The live equity venue plus the adjusted research store (E3.4).
_EQUITY_LIKE: frozenset[str] = frozenset(EQUITY_EXCHANGES) | {"alpaca_adj"}


def cost_overrides_for(exchange: str) -> dict[str, float]:
    """Backtest-config cost overrides for a venue (empty = keep defaults).

    Callers building a ``BacktestConfig`` for an equity venue apply::

        config_kwargs.update(cost_overrides_for(exchange))
    """
    if exchange in _EQUITY_LIKE:
        return {"fee_rate_bps": EQUITY_FEE_RATE_BPS, "slippage_bps": EQUITY_SLIPPAGE_BPS}
    return {}


def venue_overrides_for(exchange: str) -> dict[str, object]:
    """Full BacktestConfig overrides for a venue: costs + execution semantics.

    Equity venues get next-open execution (decision at close, fill at the
    next session's open — E3.1) and gap-aware SL/TP fills (an overnight gap
    through a barrier fills at the open — E3.2) on top of the cost preset.
    Crypto venues get an empty dict: engine defaults, byte-identical.
    """
    if exchange not in _EQUITY_LIKE:
        return {}
    overrides: dict[str, object] = dict(cost_overrides_for(exchange))
    overrides.update({"exchange": exchange, "execution_mode": "next_open", "gap_aware_exits": True})
    return overrides
