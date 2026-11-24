"""Unit tests for the bucket-cap enforcement on strategy create/update.

Pins the contract:
* create_strategy raises BucketCapExceededError if the new strategy's
  max_allocation_pct would push its bucket over cap
* update_strategy raises the same when max_allocation_pct or is_active
  changes in a way that adds to bucket utilization
* The check correctly EXCLUDES the strategy being updated from its
  own bucket utilization (so raising your own allocation isn't
  double-counted)

These tests use the BucketCapExceededError exception logic directly
(via _check_bucket_cap path) on a mocked session. Integration with the
HTTP layer is tested separately in routes-level tests.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from strategy_registry_svc.service import (
    BucketCapExceededError,
    StrategyRegistryService,
)

from platform_risk.buckets import FAMILY_TO_BUCKET


@pytest.fixture(autouse=True)
def _dynamic_family(monkeypatch: pytest.MonkeyPatch) -> None:
    """No shipped family is high-turnover, so register one for the dynamic-bucket tests."""
    monkeypatch.setitem(FAMILY_TO_BUCKET, "scalping", "dynamic")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _FakeStrategy:
    """Minimal fake replacing the Strategy ORM model."""

    def __init__(self, strategy_id: str, family: str, max_allocation_pct: float, is_active: bool = True) -> None:
        self.strategy_id = strategy_id
        self.family = family
        self.max_allocation_pct = max_allocation_pct
        self.is_active = is_active


def _make_service_with_strategies(strategies: list[_FakeStrategy]) -> StrategyRegistryService:
    """Make a StrategyRegistryService whose session.execute(SELECT) returns
    the given strategies."""
    session = MagicMock()

    # Mock _tag_audit_session to be a no-op (we're not testing the GUC path)
    async def _fake_execute(*args, **kwargs):
        # Mock the result from a SELECT Strategy query
        result = MagicMock()
        scalars = MagicMock()
        scalars.all = lambda: strategies
        result.scalars = lambda: scalars
        return result

    session.execute = AsyncMock(side_effect=_fake_execute)
    svc = StrategyRegistryService(session)
    svc._audit_tagged = True  # skip the GUC dance in tests
    return svc


# ---------------------------------------------------------------------------
# _check_bucket_cap direct behavior
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_check_bucket_cap_passes_under_limit() -> None:
    """Adding 10% to conservative when bucket is at 30% → passes (40 < 70)."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 30.0, True),
        ]
    )
    # 10% more conservative — under 70% cap
    await svc._check_bucket_cap(family="momentum", proposed_allocation_pct=10.0)
    # No exception → pass


@pytest.mark.asyncio
async def test_check_bucket_cap_rejects_over_limit() -> None:
    """Adding 50% to conservative when bucket is at 30% → fails (80 > 70)."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 30.0, True),
        ]
    )
    with pytest.raises(BucketCapExceededError) as exc_info:
        await svc._check_bucket_cap(family="momentum", proposed_allocation_pct=50.0)
    e = exc_info.value
    assert e.bucket == "conservative"
    assert e.cap_pct == 70.0
    assert e.would_be_pct == pytest.approx(80.0)


@pytest.mark.asyncio
async def test_check_bucket_cap_dynamic_bucket_independent() -> None:
    """Conservative bucket at cap doesn't block dynamic allocation."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 70.0, True),  # conservative at cap
        ]
    )
    # 25% dynamic — under 30% cap; should pass
    await svc._check_bucket_cap(family="scalping", proposed_allocation_pct=25.0)


@pytest.mark.asyncio
async def test_check_bucket_cap_excludes_self_on_update() -> None:
    """When raising your own allocation, you don't get double-counted."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 65.0, True),
        ]
    )
    # Trying to raise 'a' to 70% — without exclusion, bucket = 65+70 = 135% (over)
    # WITH exclude, bucket = 0 + 70 = 70% (at cap, allowed)
    await svc._check_bucket_cap(
        family="tsmom",
        proposed_allocation_pct=70.0,
        exclude_strategy_id="a",
    )


@pytest.mark.asyncio
async def test_check_bucket_cap_inactive_strategies_dont_count() -> None:
    """Inactive strategies don't consume bucket capacity."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 60.0, True),
            _FakeStrategy("b", "momentum", 30.0, False),  # inactive
        ]
    )
    # The MagicMock filter only returns active=true rows in real query,
    # but our fake returns everything — the _check_bucket_cap excludes
    # is_active=False in its dict comprehension. Test the inclusion logic.
    # 60% active conservative + new 5% → 65% — under cap, allowed
    await svc._check_bucket_cap(family="tsmom", proposed_allocation_pct=5.0)


@pytest.mark.asyncio
async def test_check_bucket_cap_default_caps() -> None:
    """Default caps are 70/30 (matching DEFAULT_BUCKET_CAPS)."""
    svc = _make_service_with_strategies([])
    # 30% dynamic = exactly at cap → still allowed (only strictly > is rejected)
    await svc._check_bucket_cap(family="scalping", proposed_allocation_pct=30.0)
    # 30.001% dynamic > 30% cap → rejected
    with pytest.raises(BucketCapExceededError):
        await svc._check_bucket_cap(family="scalping", proposed_allocation_pct=30.001)


@pytest.mark.asyncio
async def test_check_bucket_cap_unmapped_family_treated_as_conservative() -> None:
    """A new/unknown family defaults to the conservative bucket."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 65.0, True),
        ]
    )
    # 'future_family' would default to conservative. 65+10=75 > 70 → rejected.
    with pytest.raises(BucketCapExceededError) as exc_info:
        await svc._check_bucket_cap(family="future_family", proposed_allocation_pct=10.0)
    assert exc_info.value.bucket == "conservative"


@pytest.mark.asyncio
async def test_bucket_cap_exceeded_error_carries_full_context() -> None:
    """The exception carries enough info for the HTTP layer to surface a useful 422."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 65.0, True),
        ]
    )
    with pytest.raises(BucketCapExceededError) as exc_info:
        await svc._check_bucket_cap(family="momentum", proposed_allocation_pct=10.0)
    e = exc_info.value
    # Bucket name accessible
    assert e.bucket == "conservative"
    # Cap accessible
    assert e.cap_pct == 70.0
    # Computed projected utilization accessible
    assert e.would_be_pct == pytest.approx(75.0)
    # Reason string is human-readable
    assert "conservative_bucket_over_cap" in e.reason
    assert "65.0%" in e.reason
    # __str__ formats it for HTTP detail
    assert "Bucket 'conservative' cap exceeded" in str(e)


# ---------------------------------------------------------------------------
# update_strategy effective-contribution logic (2026-05-19 drift fix)
# ---------------------------------------------------------------------------
# These tests pin the effective-contribution gate in update_strategy:
#
#   effective_before = old_alloc  if currently active  else 0
#   effective_after  = new_alloc  if will be active    else 0
#   cap check runs ONLY if effective_after > effective_before
#
# So a strategy that is already over its bucket's cap can always be
# reduced; only changes that add to utilization are checked.


class _FakeSession:
    """Async session mock that returns a fixed strategy on get and a fixed list on select."""

    def __init__(self, strategy: _FakeStrategy, all_strategies: list[_FakeStrategy]) -> None:
        self._strategy = strategy
        self._all = all_strategies

    async def execute(self, query, *args, **kwargs):
        result = MagicMock()
        scalars = MagicMock()
        # _get_strategy_or_none issues a WHERE strategy_id=... query
        # _check_bucket_cap issues a SELECT all query
        # We can't easily distinguish them here, so return the full list always.
        # This means _get_strategy_or_none will return the first element (scalar_one_or_none).
        scalars.all = lambda: self._all
        scalars.scalar_one_or_none = lambda: self._strategy  # for scalar_one_or_none
        result.scalars = lambda: scalars
        result.scalar_one_or_none = lambda: self._strategy
        return result

    async def flush(self):
        pass


def _make_update_svc(
    strategy: _FakeStrategy,
    all_strategies: list[_FakeStrategy],
) -> StrategyRegistryService:
    """Create a StrategyRegistryService pre-wired for update_strategy tests."""
    from unittest.mock import AsyncMock

    session = MagicMock()

    # get_strategy (calls scalar_one_or_none)
    async def _execute_side_effect(*args, **kwargs):
        result = MagicMock()
        scalars_mock = MagicMock()
        scalars_mock.all.return_value = all_strategies
        scalars_mock.scalar_one_or_none.return_value = strategy
        result.scalars.return_value = scalars_mock
        result.scalar_one_or_none.return_value = strategy
        return result

    session.execute = AsyncMock(side_effect=_execute_side_effect)
    session.flush = AsyncMock()

    svc = StrategyRegistryService(session)
    svc._audit_tagged = True
    return svc


@pytest.mark.asyncio
async def test_update_reducing_active_allocation_skips_cap_check() -> None:
    """Reducing an active strategy's allocation never triggers the cap check.

    Strategy at 65% in a bucket at 65% total. Reducing it to 10% should pass
    even if the bucket were over cap (since the bucket can only get SMALLER).
    """
    strategy = _FakeStrategy("a", "tsmom", 65.0, True)
    svc = _make_update_svc(strategy, [strategy])

    from strategy_registry_svc.schemas import StrategyUpdate

    # 65 → 10 on an active strategy: effective_before=65, effective_after=10 → no cap check
    update = StrategyUpdate(max_allocation_pct=10.0)
    updated = await svc.update_strategy("a", update)
    assert updated.max_allocation_pct == 10.0


@pytest.mark.asyncio
async def test_update_increasing_active_allocation_enforces_cap() -> None:
    """Raising an active strategy's allocation runs the cap check."""
    # Bucket at 65 (one other strategy). Raising 'a' from 0 (well, 'a' isn't in others)
    # to 10 would add 10 → 75 > 70 cap.
    other = _FakeStrategy("other", "tsmom", 65.0, True)
    strategy = _FakeStrategy("a", "momentum", 5.0, True)
    svc = _make_update_svc(strategy, [other, strategy])

    from strategy_registry_svc.schemas import StrategyUpdate

    # 5 → 10 on active strategy: effective_before=5, effective_after=10
    # After exclusion, bucket = 65 (other). 65 + 10 = 75 > 70 cap → should raise
    with pytest.raises(BucketCapExceededError):
        await svc.update_strategy("a", StrategyUpdate(max_allocation_pct=10.0))


@pytest.mark.asyncio
async def test_update_deactivation_skips_cap_check() -> None:
    """Deactivating a strategy (is_active True→False) never triggers cap check.

    Deactivation removes the strategy from the bucket — the total only goes down.
    """
    strategy = _FakeStrategy("a", "tsmom", 65.0, True)
    svc = _make_update_svc(strategy, [strategy])

    from strategy_registry_svc.schemas import StrategyUpdate

    # effective_before=65, effective_after=0 (deactivating) → no cap check
    update = StrategyUpdate(is_active=False)
    updated = await svc.update_strategy("a", update)
    assert updated.is_active is False


@pytest.mark.asyncio
async def test_update_reactivation_at_same_value_skips_cap_check() -> None:
    """Re-activating at the same allocation as when deactivated skips cap check.

    Scenario: strategy was at 30%, deactivated, then re-activated at 30%.
    effective_before=0 (inactive), effective_after=30. This IS an increase so
    the cap check RUNS — but it should PASS if the bucket has room.
    """
    # Bucket is empty (no other active strategies). Re-activate at 30% — fits under 70% cap.
    strategy = _FakeStrategy("a", "momentum", 30.0, False)
    svc = _make_update_svc(strategy, [strategy])

    from strategy_registry_svc.schemas import StrategyUpdate

    update = StrategyUpdate(is_active=True)
    updated = await svc.update_strategy("a", update)
    assert updated.is_active is True


@pytest.mark.asyncio
async def test_update_reactivation_blocked_when_bucket_full() -> None:
    """Re-activating a strategy that would push an ALREADY-FULL bucket over cap is blocked.

    This is the correct behavior: re-activating at 10% when the bucket is at 65%
    already (from other active strategies) would produce 65+10=75 > 70 cap.
    """
    other = _FakeStrategy("other", "tsmom", 65.0, True)
    strategy = _FakeStrategy("a", "momentum", 10.0, False)  # inactive
    svc = _make_update_svc(strategy, [other, strategy])

    from strategy_registry_svc.schemas import StrategyUpdate

    with pytest.raises(BucketCapExceededError):
        await svc.update_strategy("a", StrategyUpdate(is_active=True))


@pytest.mark.asyncio
async def test_update_no_allocation_fields_skips_cap_check() -> None:
    """Updating unrelated fields (name, description) never triggers cap check."""
    strategy = _FakeStrategy("a", "tsmom", 60.0, True)
    svc = _make_update_svc(strategy, [strategy])

    from strategy_registry_svc.schemas import StrategyUpdate

    # No allocation fields → effective_before = effective_after = 60 → no check
    update = StrategyUpdate(name="Renamed strategy")
    updated = await svc.update_strategy("a", update)
    assert updated.max_allocation_pct == 60.0
