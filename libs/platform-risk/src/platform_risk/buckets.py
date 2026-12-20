"""Two-bucket portfolio allocation: conservative vs dynamic.

The book is split into a **conservative** bucket (slow-cadence strategies)
and a **dynamic** bucket (high-turnover strategies such as scalping), each
with its own allocation cap (default 70% / 30%, configurable).

The family -> bucket mapping is static: a new family is added to
``FAMILY_TO_BUCKET`` here, not per strategy. Unmapped families default to
the conservative bucket. Pure mapping and helpers, no state; shared by the
risk engine (enforcement) and the strategy registry (cap checks).
"""

from __future__ import annotations

from typing import Any, Final, Literal

BucketName = Literal["conservative", "dynamic"]


# Static family → bucket mapping.
#
# Add new families here as they're chartered. The default if a family is
# unmapped is "conservative" — safer to under-utilise the dynamic bucket
# than to misclassify a new low-cadence family.
FAMILY_TO_BUCKET: Final[dict[str, BucketName]] = {
    # Every shipped family trades at a slow cadence (a handful to a few
    # dozen trades per symbol per year), so all of them are conservative.
    # High-turnover families (scalping, market making) belong in "dynamic".
    "momentum": "conservative",
    "mean_reversion": "conservative",
    "breakout": "conservative",
    "trend_following": "conservative",
    "tsmom": "conservative",
    "pairs_trading": "conservative",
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
    strategies: list[dict[str, Any]],
    cap_conservative: float = 70.0,
    cap_dynamic: float = 30.0,
) -> dict[str, dict[str, Any]]:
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
    current_strategies: list[dict[str, Any]],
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
