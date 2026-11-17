"""Strategy catalog for operator backtests — status labels + backtestable flag.

Aggregates the strategy registry into a picker the dashboard can group by
lifecycle status, WITHOUT hiding dead strategies: killed/retired ones stay
selectable and carry a "why" so the operator knows what they're re-running.

``backtestable`` reflects whether the engine can actually run the family with
candles (``order_imbalance`` needs L2 LOB, so it's excluded).

The label/why helpers are pure and unit-tested; ``fetch_catalog`` pages the
registry over HTTP and maps each row.
"""

from __future__ import annotations

from typing import Any

import httpx

from backtest_engine_svc.runner import (
    FUNDING_ARB_FAMILY,
    LIQUIDATION_CASCADE_FAMILY,
    ORDER_IMBALANCE_FAMILY,
    PAIRS_TRADING_FAMILY,
    PERP_SPOT_BASIS_FAMILY,
    TSMOM_FAMILY,
    VOL_EXPANSION_BREAKOUT_FAMILY,
    VOLUME_SPIKE_CONTINUATION_FAMILY,
)

try:  # the generic per-bar families the engine can dispatch
    from platform_strategies.evaluators import EVALUATOR_REGISTRY

    _GENERIC_FAMILIES: frozenset[str] = frozenset(EVALUATOR_REGISTRY.keys())
except Exception:  # pragma: no cover - defensive; registry import is normally fine
    _GENERIC_FAMILIES = frozenset()

_DEDICATED_FAMILIES: frozenset[str] = frozenset(
    {
        PAIRS_TRADING_FAMILY,
        TSMOM_FAMILY,
        FUNDING_ARB_FAMILY,
        LIQUIDATION_CASCADE_FAMILY,
        PERP_SPOT_BASIS_FAMILY,
        VOL_EXPANSION_BREAKOUT_FAMILY,
        VOLUME_SPIKE_CONTINUATION_FAMILY,
    }
)

#: Families the engine can backtest from OHLCV candles. order_imbalance needs
#: L2 LOB snapshots, not candles, so it is intentionally excluded.
BACKTESTABLE_FAMILIES: frozenset[str] = (_DEDICATED_FAMILIES | _GENERIC_FAMILIES) - {ORDER_IMBALANCE_FAMILY}

_PAPER_STAGES = frozenset({"backtested", "walk_forward", "wf_validated", "sandbox", "sb_validated"})
_SHADOW_STAGES = frozenset({"shadow", "sh_validated"})

#: Reasons that mean a strategy was killed at a validation gate (vs. routine retire).
_KILL_REASONS = frozenset({"mainnet_validation_failed"})


def status_label(*, current_stage: str, is_active: bool, deactivation_reason: str | None) -> str:
    """Map registry lifecycle → an operator-facing status label."""
    stage = (current_stage or "").lower()
    if stage == "retired":
        return "KILLED" if deactivation_reason in _KILL_REASONS else "RETIRED"
    if not is_active:
        return "PAUSED"
    if stage == "live":
        return "LIVE"
    if stage == "approved":
        return "VALIDATED"
    if stage in _SHADOW_STAGES:
        return "SHADOW"
    if stage in _PAPER_STAGES:
        return "PAPER"
    if stage == "proposed":
        return "EXPERIMENTAL"
    return stage.upper() or "UNKNOWN"


def why_text(*, current_stage: str, is_active: bool, deactivation_reason: str | None) -> str | None:
    """Human explanation for retired/killed/paused strategies (else None)."""
    stage = (current_stage or "").lower()
    reason = deactivation_reason
    if stage == "retired":
        if reason in _KILL_REASONS:
            return "Killed: failed mainnet validation"
        return f"Retired: {reason}" if reason else "Retired"
    if not is_active:
        return f"Paused: {reason}" if reason else "Paused (manual)"
    return None


def catalog_item(strategy: dict[str, Any]) -> dict[str, Any]:
    """Map one registry StrategyResponse dict to a catalog entry."""
    stage = strategy.get("current_stage", "")
    is_active = bool(strategy.get("is_active", False))
    reason = strategy.get("deactivation_reason")
    family = strategy.get("family", "")
    vmaj = strategy.get("version_major", 1)
    vmin = strategy.get("version_minor", 0)
    vpatch = strategy.get("version_patch", 0)
    return {
        "strategy_id": strategy.get("strategy_id"),
        "name": strategy.get("name"),
        "family": family,
        "version": f"{vmaj}.{vmin}.{vpatch}",
        "symbols": strategy.get("symbols", []),
        "intervals": strategy.get("intervals", []),
        "regime_compatibility": strategy.get("regime_compatibility", []),
        "parameters": strategy.get("parameters", {}),
        "current_stage": stage,
        "is_active": is_active,
        "deactivation_reason": reason,
        "status_label": status_label(current_stage=stage, is_active=is_active, deactivation_reason=reason),
        "why": why_text(current_stage=stage, is_active=is_active, deactivation_reason=reason),
        "backtestable": family in BACKTESTABLE_FAMILIES,
    }


async def fetch_catalog(
    client: httpx.AsyncClient,
    registry_url: str,
    *,
    page_size: int = 200,
    max_pages: int = 20,
) -> list[dict[str, Any]]:
    """Page the registry and return catalog items for every strategy."""
    items: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        # Trailing slash is the canonical path (the registry list route is
        # ``@router.get("/")`` under prefix ``/api/v1/strategies``). Without it
        # FastAPI 307-redirects, and httpx (follow_redirects=False by default)
        # doesn't follow it — the catalog silently came back empty.
        resp = await client.get(
            f"{registry_url}/api/v1/strategies/",
            params={"page": page, "limit": page_size},
        )
        resp.raise_for_status()
        body = resp.json()
        rows = body.get("items", [])
        items.extend(catalog_item(r) for r in rows)
        if len(rows) < page_size:
            break
    return items
