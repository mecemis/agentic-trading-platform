"""ETF flow signal -- the institutional bid through the regulated wrapper.

Reduces the per-ETF daily net-inflow series (written by the SoSoValue adapter) to a
small, honest signal: the latest settled daily net inflow, the trailing-window sum
(this week's flow), and a direction. This is the one input the crypto-native macro
regime (mcap / dominance / stablecoins) can't see — outside money, not rotation
within crypto.

Pure and deterministic. Degrades to neutral / None on thin history rather than lying.
Honest scope: a *context* gauge (is TradFi adding or trimming?), not a timing signal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from narrative_svc.store.base import FeatureStore

_ENTITY = "etf"
_INFLOW = "etf_net_inflow"
_ASSETS = "etf_net_assets"

# US spot ETFs whose daily net flow we surface as the institutional-bid signal.
US_SPOT_ETF_IDS = ("us-btc-spot", "us-eth-spot")


@dataclass(frozen=True)
class EtfFlowSignal:
    etf_id: str
    latest_net_inflow: float | None  # most recent settled daily net inflow USD
    latest_date: str | None  # iso date of that reading
    window_net_inflow: float | None  # sum over the trailing window USD
    window_days: int
    net_assets: float | None  # latest total ETF net assets USD
    direction: str  # "inflow" | "outflow" | "neutral"


async def etf_flow_signal(
    store: FeatureStore,
    now: datetime,
    *,
    etf_id: str,
    window_days: int = 7,
) -> EtfFlowSignal:
    latest = await store.latest(_ENTITY, etf_id, _INFLOW, as_of=now)
    assets = await store.latest(_ENTITY, etf_id, _ASSETS, as_of=now)
    series = await store.history(_ENTITY, etf_id, _INFLOW, since=now - timedelta(days=window_days), until=now)

    window_sum = sum(o.value for o in series) if series else None
    if window_sum is None or window_sum == 0.0:
        direction = "neutral"
    elif window_sum > 0.0:
        direction = "inflow"
    else:
        direction = "outflow"

    return EtfFlowSignal(
        etf_id=etf_id,
        latest_net_inflow=latest.value if latest else None,
        latest_date=latest.observed_at.date().isoformat() if latest else None,
        window_net_inflow=window_sum,
        window_days=window_days,
        net_assets=assets.value if assets else None,
        direction=direction,
    )
