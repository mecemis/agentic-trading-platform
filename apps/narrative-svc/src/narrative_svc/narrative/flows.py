"""Capital-flow / sector-rotation metrics.

Answers "where is capital rotating?" from data already in the point-in-time store
(narrative market cap / TVL / volume) plus the stablecoin-supply regime. Rotation is
measured as the change in a narrative's *share* of each aggregate — the broad,
market-wide price move cancels in the share, so what's left is genuine rotation
between sectors rather than everything moving together.

Pure and deterministic. The narrative-level signal needs the store to have at least
two snapshots spanning the window; with thin history it degrades to neutral rather
than lying. The stablecoin regime is backfilled by its adapter so it works day one.

Honest scope: this is a *monitoring* signal. Down-weighting on outflow / using it as
context is justified; tilting capital toward inflow is a forward-test, not yet proven
(the H0 work killed the naive momentum tilt on a clean universe).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from narrative_svc.store.base import FeatureStore

# Aggregates whose share-shift defines rotation: capital (mcap), real liquidity
# (TVL), and attention/turnover (volume).
_FLOW_METRICS = ("market_cap", "tvl", "volume_24h")

_STABLE_ENTITY = "stablecoins"
_STABLE_METRIC = "total_circulating_usd"


def share(value: float, total: float) -> float:
    """A value's fraction of an aggregate (0 when the aggregate is empty)."""
    return value / total if total else 0.0


def _centered_rank(value: float, population: list[float]) -> float:
    """Fractional (mid) rank in [0, 1]: ~0 at the minimum, ~1 at the maximum, 0.5
    at the median. Unlike a ``<=`` percentile this does not bias the minimum to a
    positive rank, so the rotation score is symmetric for small populations too."""
    n = len(population)
    if n == 0:
        return 0.5
    below = sum(1 for p in population if p < value)
    equal = sum(1 for p in population if p == value)
    return (below + 0.5 * equal) / n


@dataclass(frozen=True)
class NarrativeFlow:
    narrative_id: str
    market_cap: float
    mcap_share: float  # current fraction of total narrative market cap
    mcap_share_change: float  # Δ share over the window (the rotation primitive)
    tvl_share_change: float
    volume_share_change: float
    mcap_flow_usd: float  # ≈ dollars rotated in/out = mcap_share_change × total now
    rotation_score: float  # [-1, 1]: cross-sectional rank blend of the share shifts
    direction: str  # "inflow" | "outflow" | "neutral"


async def _latest_value(store: FeatureStore, nid: str, metric: str, as_of: datetime) -> float | None:
    obs = await store.latest("narrative", nid, metric, as_of=as_of)
    return obs.value if obs else None


async def _baseline_value(store: FeatureStore, nid: str, metric: str, then: datetime, now: datetime) -> float | None:
    """Value at the window start, or the earliest point in-window if history is
    shorter than the window — so the signal works before a full window accrues."""
    at_then = await store.latest("narrative", nid, metric, as_of=then)
    if at_then is not None:
        return at_then.value
    series = await store.history("narrative", nid, metric, since=then, until=now)
    return series[0].value if series else None


async def narrative_flows(
    store: FeatureStore,
    now: datetime,
    *,
    window_days: int = 30,
    inflow_threshold: float = 0.25,
) -> list[NarrativeFlow]:
    """Per-narrative rotation, sorted strongest-inflow first."""
    then = now - timedelta(days=window_days)
    nids = await store.entities("narrative", as_of=now)

    now_vals: dict[str, dict[str, float]] = {m: {} for m in _FLOW_METRICS}
    then_vals: dict[str, dict[str, float]] = {m: {} for m in _FLOW_METRICS}
    for nid in nids:
        for m in _FLOW_METRICS:
            v_now = await _latest_value(store, nid, m, now)
            if v_now is not None:
                now_vals[m][nid] = v_now
            v_then = await _baseline_value(store, nid, m, then, now)
            if v_then is not None:
                then_vals[m][nid] = v_then

    totals_now = {m: sum(now_vals[m].values()) for m in _FLOW_METRICS}
    totals_then = {m: sum(then_vals[m].values()) for m in _FLOW_METRICS}

    # Per-narrative share change per metric; missing either end → neutral (0).
    share_change: dict[str, dict[str, float]] = {m: {} for m in _FLOW_METRICS}
    for m in _FLOW_METRICS:
        for nid in nids:
            vn, vt = now_vals[m].get(nid), then_vals[m].get(nid)
            if vn is None or vt is None:
                share_change[m][nid] = 0.0
            else:
                share_change[m][nid] = share(vn, totals_now[m]) - share(vt, totals_then[m])

    # Cross-sectional rank per metric — only dimensions that actually vary count,
    # so a flat/absent dimension does not wash the score toward a false signal.
    ranks: dict[str, dict[str, float]] = {m: {} for m in _FLOW_METRICS}
    for m in _FLOW_METRICS:
        pop = list(share_change[m].values())
        if pop and max(pop) > min(pop):
            ranks[m] = {nid: _centered_rank(share_change[m][nid], pop) for nid in nids}

    out: list[NarrativeFlow] = []
    for nid in nids:
        nid_ranks = [ranks[m][nid] for m in _FLOW_METRICS if nid in ranks[m]]
        rotation = (2.0 * (sum(nid_ranks) / len(nid_ranks)) - 1.0) if nid_ranks else 0.0
        if rotation > inflow_threshold:
            direction = "inflow"
        elif rotation < -inflow_threshold:
            direction = "outflow"
        else:
            direction = "neutral"
        mcap_now = now_vals["market_cap"].get(nid, 0.0)
        msc = share_change["market_cap"][nid]
        out.append(
            NarrativeFlow(
                narrative_id=nid,
                market_cap=mcap_now,
                mcap_share=share(mcap_now, totals_now["market_cap"]),
                mcap_share_change=msc,
                tvl_share_change=share_change["tvl"][nid],
                volume_share_change=share_change["volume_24h"][nid],
                mcap_flow_usd=msc * totals_now["market_cap"],
                rotation_score=rotation,
                direction=direction,
            )
        )
    out.sort(key=lambda f: f.rotation_score, reverse=True)
    return out


async def stablecoin_regime(
    store: FeatureStore,
    now: datetime,
    *,
    windows: tuple[int, ...] = (7, 30),
    eps: float = 0.005,
) -> dict[str, object]:
    """Aggregate stablecoin supply + its momentum = dry powder entering/leaving crypto."""
    latest = await store.latest("market", _STABLE_ENTITY, _STABLE_METRIC, as_of=now)
    supply = latest.value if latest else None

    momentum: dict[str, float | None] = {}
    for w in windows:
        prior = await store.latest("market", _STABLE_ENTITY, _STABLE_METRIC, as_of=now - timedelta(days=w))
        if supply is not None and prior is not None and prior.value:
            momentum[f"{w}d"] = supply / prior.value - 1.0
        else:
            momentum[f"{w}d"] = None

    longest = momentum.get(f"{max(windows)}d") if windows else None
    if longest is None:
        direction = "flat"
    elif longest > eps:
        direction = "expanding"
    elif longest < -eps:
        direction = "contracting"
    else:
        direction = "flat"

    return {"supply": supply, "momentum": momentum, "direction": direction}
