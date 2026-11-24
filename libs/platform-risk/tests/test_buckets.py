"""Unit tests for the platform_risk.buckets two-bucket allocation module.

Pins the family → bucket mapping + utilization math + cap-check semantics.
"""

from __future__ import annotations

import pytest

from platform_risk.buckets import (
    DEFAULT_BUCKET_CAPS,
    FAMILY_TO_BUCKET,
    check_bucket_cap_for_new_allocation,
    compute_bucket_utilization,
    get_bucket,
    is_conservative,
    is_dynamic,
)


@pytest.fixture(autouse=True)
def _dynamic_family(monkeypatch: pytest.MonkeyPatch) -> None:
    """No shipped family is high-turnover, so register one for the dynamic-bucket tests."""
    monkeypatch.setitem(FAMILY_TO_BUCKET, "scalping", "dynamic")


class TestFamilyMapping:
    def test_tsmom_is_conservative(self) -> None:
        assert get_bucket("tsmom") == "conservative"
        assert is_conservative("tsmom") is True
        assert is_dynamic("tsmom") is False

    def test_every_shipped_family_is_conservative(self) -> None:
        for family in ("momentum", "mean_reversion", "breakout", "trend_following", "pairs_trading"):
            assert get_bucket(family) == "conservative"

    def test_registered_high_turnover_family_is_dynamic(self) -> None:
        assert get_bucket("scalping") == "dynamic"
        assert is_dynamic("scalping") is True
        assert is_conservative("scalping") is False

    def test_unmapped_family_defaults_to_conservative(self) -> None:
        # Safer to under-utilise dynamic than mis-classify a new family
        assert get_bucket("future_unknown_family") == "conservative"

    def test_all_currently_mapped_families_are_either(self) -> None:
        for family, bucket in FAMILY_TO_BUCKET.items():
            assert bucket in ("conservative", "dynamic"), f"{family} maps to invalid bucket {bucket}"


class TestDefaultCaps:
    def test_caps_sum_to_100(self) -> None:
        total = DEFAULT_BUCKET_CAPS["conservative"] + DEFAULT_BUCKET_CAPS["dynamic"]
        assert total == 100.0, f"caps sum to {total}, expected 100"

    def test_conservative_majority(self) -> None:
        assert DEFAULT_BUCKET_CAPS["conservative"] > DEFAULT_BUCKET_CAPS["dynamic"]


class TestComputeBucketUtilization:
    def test_empty_strategies(self) -> None:
        util = compute_bucket_utilization([])
        assert util["conservative"]["utilization_pct"] == 0.0
        assert util["dynamic"]["utilization_pct"] == 0.0
        assert util["conservative"]["headroom_pct"] == 70.0
        assert util["dynamic"]["headroom_pct"] == 30.0

    def test_inactive_strategies_excluded(self) -> None:
        strategies = [
            {"family": "tsmom", "max_allocation_pct": 10.0, "is_active": False},
            {"family": "momentum", "max_allocation_pct": 15.0, "is_active": True},
        ]
        util = compute_bucket_utilization(strategies)
        assert util["conservative"]["utilization_pct"] == 15.0

    def test_mixed_buckets(self) -> None:
        strategies = [
            {"family": "tsmom", "max_allocation_pct": 10.0, "is_active": True},
            {"family": "momentum", "max_allocation_pct": 20.0, "is_active": True},
            {"family": "scalping", "max_allocation_pct": 5.0, "is_active": True},
        ]
        util = compute_bucket_utilization(strategies)
        assert util["conservative"]["utilization_pct"] == 30.0
        assert util["dynamic"]["utilization_pct"] == 5.0
        assert util["conservative"]["headroom_pct"] == 40.0
        assert util["dynamic"]["headroom_pct"] == 25.0
        assert util["conservative"]["over_cap"] is False
        assert util["dynamic"]["over_cap"] is False

    def test_over_cap_flagged(self) -> None:
        strategies = [
            {"family": "tsmom", "max_allocation_pct": 50.0, "is_active": True},
            {"family": "momentum", "max_allocation_pct": 30.0, "is_active": True},
            # 80% > 70% conservative cap
        ]
        util = compute_bucket_utilization(strategies)
        assert util["conservative"]["utilization_pct"] == 80.0
        assert util["conservative"]["over_cap"] is True
        assert util["conservative"]["headroom_pct"] == -10.0

    def test_custom_caps_respected(self) -> None:
        strategies = [
            {"family": "tsmom", "max_allocation_pct": 45.0, "is_active": True},
        ]
        # Lower cap = should now be over
        util = compute_bucket_utilization(
            strategies,
            cap_conservative=40.0,
            cap_dynamic=60.0,
        )
        assert util["conservative"]["over_cap"] is True
        assert util["dynamic"]["cap_pct"] == 60.0


class TestCheckBucketCapForNewAllocation:
    def test_under_cap_allowed(self) -> None:
        current = [
            {"family": "tsmom", "max_allocation_pct": 30.0, "is_active": True},
        ]
        # Adding 10% conservative → 40% total, well under 70% cap
        allowed, reason = check_bucket_cap_for_new_allocation(
            family="momentum",
            proposed_allocation_pct=10.0,
            current_strategies=current,
        )
        assert allowed is True
        assert reason == "ok"

    def test_over_cap_rejected(self) -> None:
        current = [
            {"family": "tsmom", "max_allocation_pct": 65.0, "is_active": True},
        ]
        # Adding 10% conservative → 75% total, over 70% cap
        allowed, reason = check_bucket_cap_for_new_allocation(
            family="momentum",
            proposed_allocation_pct=10.0,
            current_strategies=current,
        )
        assert allowed is False
        assert "conservative_bucket_over_cap" in reason
        assert "75.0%" in reason
        assert "70.0%" in reason

    def test_dynamic_bucket_isolation(self) -> None:
        """Conservative-bucket usage does NOT affect dynamic-bucket cap."""
        current = [
            {"family": "tsmom", "max_allocation_pct": 70.0, "is_active": True},
            # Conservative is exactly at cap; dynamic still has full 30%
        ]
        allowed, reason = check_bucket_cap_for_new_allocation(
            family="scalping",
            proposed_allocation_pct=25.0,
            current_strategies=current,
        )
        assert allowed is True

    def test_dynamic_over_its_own_cap(self) -> None:
        current = [
            {"family": "scalping", "max_allocation_pct": 20.0, "is_active": True},
        ]
        allowed, reason = check_bucket_cap_for_new_allocation(
            family="scalping",
            proposed_allocation_pct=15.0,
            current_strategies=current,
        )
        # 20 + 15 = 35 > 30 cap
        assert allowed is False
        assert "dynamic_bucket_over_cap" in reason

    def test_inactive_dont_count(self) -> None:
        """Inactive strategies don't consume bucket capacity."""
        current = [
            {"family": "tsmom", "max_allocation_pct": 60.0, "is_active": False},
            # 60% inactive, so bucket is at 0%
        ]
        allowed, _ = check_bucket_cap_for_new_allocation(
            family="momentum",
            proposed_allocation_pct=50.0,
            current_strategies=current,
        )
        assert allowed is True
