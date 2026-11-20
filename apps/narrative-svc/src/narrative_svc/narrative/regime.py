"""Crypto-native macro regime -- a risk-on / risk-off overlay.

Three free, crypto-native inputs (no TradFi key needed): total market-cap trend,
BTC-dominance trend (falling dominance = alt risk-on), and stablecoin dry powder.
Each casts a vote; the majority sets the regime. Honest scope: a *context* gauge
for the whole book, not a validated timing signal. Degrades to neutral on thin data.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from narrative_svc.narrative.flows import stablecoin_regime
from narrative_svc.store.base import FeatureStore

_MARKET = "crypto"


async def _val(store: FeatureStore, metric: str, as_of: datetime) -> float | None:
    obs = await store.latest("market", _MARKET, metric, as_of=as_of)
    return obs.value if obs else None


def _vote(value: float | None, eps: float, *, invert: bool = False) -> int:
    """+1 if rising past eps, -1 if falling, 0 if flat/unknown. ``invert`` flips it
    (used for BTC dominance, where falling = risk-on)."""
    if value is None:
        return 0
    sign = 1 if value > eps else -1 if value < -eps else 0
    return -sign if invert else sign


async def macro_regime(
    store: FeatureStore,
    now: datetime,
    *,
    windows: tuple[int, ...] = (7, 30),
    eps: float = 0.005,
    dom_eps: float = 0.5,
) -> dict[str, Any]:
    stable = await stablecoin_regime(store, now, windows=windows)

    mcap = await _val(store, "total_market_cap", now)
    mcap_momentum: dict[str, float | None] = {}
    for w in windows:
        prior = await _val(store, "total_market_cap", now - timedelta(days=w))
        mcap_momentum[f"{w}d"] = (mcap / prior - 1.0) if (mcap and prior) else None

    dom = await _val(store, "btc_dominance", now)
    dom_change: dict[str, float | None] = {}
    for w in windows:
        prior = await _val(store, "btc_dominance", now - timedelta(days=w))
        dom_change[f"{w}d"] = (dom - prior) if (dom is not None and prior is not None) else None

    lw = f"{max(windows)}d" if windows else ""
    stable_mom = stable.get("momentum")
    stable_lw = stable_mom.get(lw) if isinstance(stable_mom, dict) else None
    votes = (
        _vote(mcap_momentum.get(lw), eps)
        + _vote(dom_change.get(lw), dom_eps, invert=True)  # falling dominance = risk-on
        + _vote(stable_lw, eps)
    )
    risk_state = "risk_on" if votes >= 2 else "risk_off" if votes <= -2 else "neutral"

    return {
        "risk_state": risk_state,
        "total_market_cap": mcap,
        "total_mcap_momentum": mcap_momentum,
        "btc_dominance": dom,
        "btc_dominance_change": dom_change,
        "stablecoin": stable,
    }
