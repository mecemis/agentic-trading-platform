"""Two-bucket portfolio allocation: conservative vs dynamic.

Phase 4 (2026-05-15) architectural addition: split the live book into a
**conservative** bucket (slow-cadence, well-validated alpha) and a
**dynamic** bucket (high-turnover scalping / microstructure). The operator's
target split is 70% conservative / 30% dynamic, configurable.

The mapping family → bucket is **static** at the platform level:
* New families are added to ``FAMILY_TO_BUCKET`` here, not per-strategy
* Bucket-level caps are configurable via env vars

This module is platform-shared (used by risk-engine for enforcement and
capital-allocation-agent for status). No state — pure mapping + helpers.

See docs/runbooks/2026-05-15-two-bucket-l2-lob-roadmap.md.
"""

from __future__ import annotations

from typing import Final, Literal

BucketName = Literal["conservative", "dynamic"]


# Static family → bucket mapping.
#
# Add new families here as they're chartered. The default if a family is
# unmapped is "conservative" — safer to under-utilise the dynamic bucket
# than to misclassify a new low-cadence family.
FAMILY_TO_BUCKET: Final[dict[str, BucketName]] = {
    # ── CONSERVATIVE BUCKET ────────────────────────────────────────────
    # Slow-cadence, well-validated alpha. Trade frequencies range from
    # ~10/year (tsmom) to ~50/year (funding-arb).
    "tsmom": "conservative",
    "funding_arb": "conservative",
    "cmom": "conservative",  # cross-sectional momentum
    "carver_ewmac": "conservative",
    "microstructure_mr": "conservative",  # Easley-style MR, low cadence
    "mean_reversion": "conservative",
    "momentum": "conservative",
    "breakout": "conservative",
    "trend_following": "conservative",
    "pairs_trading": "conservative",
    "statistical_arbitrage": "conservative",
    # Wyckoff effort-vs-result continuation. ~25 trades/symbol/year on 1h.
    # Slow-cadence; conservative bucket per actual turnover (not "dynamic"
    # in the LOB-scalping sense). Multi-symbol revalidation 2026-05-15.
    "volume_spike_continuation": "conservative",
    "vol_expansion_breakout": "conservative",
    "liquidation_cascade": "conservative",
    "perp_spot_basis": "conservative",
    # ── DYNAMIC BUCKET ─────────────────────────────────────────────────
    # High-turnover scalping / microstructure. Trade frequencies measured
    # in hundreds–thousands per day.
    "order_imbalance": "dynamic",
}


# Default caps. Operator override via env vars in risk-engine config.
DEFAULT_BUCKET_CAPS: Final[dict[BucketName, float]] = {
    "conservative": 70.0,
    "dynamic": 30.0,
}


def get_bucket(family: str) -> BucketName:
    """Return bucket for a family. Defaults to ``conservative`` on
    unmapped families — safer to under-utilise dynamic than mis-classify."""
    return FAMILY_TO_BUCKET.get(family, "conservative")


def is_conservative(family: str) -> bool:
    return get_bucket(family) == "conservative"


def is_dynamic(family: str) -> bool:
    return get_bucket(family) == "dynamic"


def compute_bucket_utilization(
    strategies: list[dict],
    cap_conservative: float = 70.0,
    cap_dynamic: float = 30.0,
) -> dict[str, dict]:
    """Compute per-bucket utilization given a list of strategy dicts.

    ``strategies`` items must have keys: ``family``, ``max_allocation_pct``,
    ``is_active``.

    Returns:
        {
          'conservative': {'utilization_pct': float, 'cap_pct': float,
                            'headroom_pct': float, 'over_cap': bool},
          'dynamic': {...},
        }
    """
    util: dict[BucketName, float] = {"conservative": 0.0, "dynamic": 0.0}
    for s in strategies:
        if not s.get("is_active", False):
            continue
        bucket = get_bucket(s.get("family", ""))
        alloc = float(s.get("max_allocation_pct", 0.0))
        util[bucket] += alloc
    return {
        "conservative": {
            "utilization_pct": util["conservative"],
            "cap_pct": cap_conservative,
            "headroom_pct": cap_conservative - util["conservative"],
            "over_cap": util["conservative"] > cap_conservative,
        },
        "dynamic": {
            "utilization_pct": util["dynamic"],
            "cap_pct": cap_dynamic,
            "headroom_pct": cap_dynamic - util["dynamic"],
            "over_cap": util["dynamic"] > cap_dynamic,
        },
    }


def check_bucket_cap_for_new_allocation(
    *,
    family: str,
    proposed_allocation_pct: float,
    current_strategies: list[dict],
    cap_conservative: float = 70.0,
    cap_dynamic: float = 30.0,
) -> tuple[bool, str]:
    """Check whether a new allocation would push its bucket over cap.

    Returns ``(allowed, reason)``. If the bucket would exceed its cap,
    returns ``(False, "<reason>")``. Otherwise ``(True, "ok")``.

    Used by risk-engine portfolio-composition check (tier 2).
    """
    bucket = get_bucket(family)
    cap = cap_conservative if bucket == "conservative" else cap_dynamic
    current_util = compute_bucket_utilization(
        current_strategies,
        cap_conservative,
        cap_dynamic,
    )
    current_pct = current_util[bucket]["utilization_pct"]
    new_total = current_pct + proposed_allocation_pct
    if new_total > cap:
        return False, (
            f"{bucket}_bucket_over_cap: proposed {proposed_allocation_pct:.1f}% "
            f"+ current {current_pct:.1f}% = {new_total:.1f}% > cap {cap:.1f}%"
        )
    return True, "ok"
