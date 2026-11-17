"""Unit tests for the operator backtest strategy catalog."""

from __future__ import annotations

import httpx
import pytest
from backtest_engine_svc.catalog import (
    BACKTESTABLE_FAMILIES,
    catalog_item,
    fetch_catalog,
    status_label,
    why_text,
)


@pytest.mark.parametrize(
    ("stage", "active", "reason", "expected"),
    [
        ("live", True, None, "LIVE"),
        ("approved", True, None, "VALIDATED"),
        ("shadow", True, None, "SHADOW"),
        ("sh_validated", True, None, "SHADOW"),
        ("sandbox", True, None, "PAPER"),
        ("wf_validated", True, None, "PAPER"),
        ("proposed", True, None, "EXPERIMENTAL"),
        ("retired", False, "mainnet_validation_failed", "KILLED"),
        ("retired", False, "auto_retire_drift", "RETIRED"),
        ("shadow", False, "is_degraded", "PAUSED"),
    ],
)
def test_status_label(stage: str, active: bool, reason: str | None, expected: str) -> None:
    assert status_label(current_stage=stage, is_active=active, deactivation_reason=reason) == expected


def test_why_text_killed() -> None:
    assert "mainnet" in (
        why_text(current_stage="retired", is_active=False, deactivation_reason="mainnet_validation_failed") or ""
    )


def test_why_text_retired_reason() -> None:
    assert (
        why_text(current_stage="retired", is_active=False, deactivation_reason="auto_retire_drift")
        == "Retired: auto_retire_drift"
    )


def test_why_text_none_for_live() -> None:
    assert why_text(current_stage="live", is_active=True, deactivation_reason=None) is None


def test_backtestable_families_include_tsmom_exclude_order_imbalance() -> None:
    assert "tsmom" in BACKTESTABLE_FAMILIES
    assert "funding_arb" in BACKTESTABLE_FAMILIES
    assert "order_imbalance" not in BACKTESTABLE_FAMILIES


def test_catalog_item_maps_killed_strategy() -> None:
    item = catalog_item(
        {
            "strategy_id": "liquidation-cascade-btc-v1",
            "name": "Liq Cascade BTC",
            "family": "liquidation_cascade",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "symbols": ["BTC-USDT"],
            "intervals": ["5m"],
            "current_stage": "retired",
            "is_active": False,
            "deactivation_reason": "mainnet_validation_failed",
            "parameters": {"x": 1},
        }
    )
    assert item["status_label"] == "KILLED"
    assert item["backtestable"] is True  # killed but still runnable
    assert item["version"] == "1.0.0"
    assert "mainnet" in item["why"]


def test_catalog_item_order_imbalance_not_backtestable() -> None:
    item = catalog_item(
        {"strategy_id": "oi-1", "family": "order_imbalance", "current_stage": "proposed", "is_active": True}
    )
    assert item["backtestable"] is False
    assert item["status_label"] == "EXPERIMENTAL"


@pytest.mark.asyncio
async def test_fetch_catalog_pages_registry() -> None:
    page1 = [
        {"strategy_id": f"s{i}", "family": "tsmom", "current_stage": "live", "is_active": True} for i in range(200)
    ]
    page2 = [{"strategy_id": "s200", "family": "tsmom", "current_stage": "retired", "is_active": False}]

    def handler(request: httpx.Request) -> httpx.Response:
        # Canonical trailing-slash path — otherwise the registry 307-redirects
        # and the catalog silently comes back empty.
        assert request.url.path == "/api/v1/strategies/"
        page = int(request.url.params.get("page", "1"))
        return httpx.Response(200, json={"items": page1 if page == 1 else page2})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        items = await fetch_catalog(client, "http://registry.test", page_size=200)
    assert len(items) == 201
    assert items[-1]["status_label"] == "RETIRED"
