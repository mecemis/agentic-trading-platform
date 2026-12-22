"""A strategy's trading definition is fixed once it leaves ``proposed``.

The promotion gates judge a strategy on backtests of its parameters; if those
could change afterwards, an approved strategy would trade something no gate
saw. Changing them means a new strategy (a new version). Name, description,
allocation and pausing stay editable at any stage.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from strategy_registry_svc.schemas import StrategyUpdate
from strategy_registry_svc.service import StrategyDefinitionFrozenError, StrategyRegistryService

pytestmark = pytest.mark.unit


def _service(stage: str) -> StrategyRegistryService:
    strategy = SimpleNamespace(
        strategy_id="s1",
        family="momentum",
        current_stage=stage,
        max_allocation_pct=10.0,
        is_active=True,
        parameters={"rsi_upper": 70},
        regime_compatibility=["trending_up"],
    )
    session = MagicMock()
    session.flush = AsyncMock()
    svc = StrategyRegistryService(session)
    svc._audit_tagged = True
    svc.get_strategy = AsyncMock(return_value=strategy)  # type: ignore[method-assign]
    svc._update_bucket_gauge = AsyncMock()  # type: ignore[method-assign]
    return svc


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"parameters": {"rsi_upper": 75}},
        {"parameter_bounds": {}},
        {"symbols": ["ETH-USDT"]},
        {"intervals": ["4h"]},
    ],
)
async def test_definition_cannot_change_after_proposed(change: dict) -> None:
    svc = _service("approved")
    with pytest.raises(StrategyDefinitionFrozenError) as info:
        await svc.update_strategy("s1", StrategyUpdate(**change))
    assert next(iter(change)) in str(info.value)


@pytest.mark.asyncio
async def test_definition_may_change_while_proposed() -> None:
    svc = _service("proposed")
    updated = await svc.update_strategy("s1", StrategyUpdate(parameters={"rsi_upper": 75}))
    assert updated.parameters == {"rsi_upper": 75}


@pytest.mark.asyncio
async def test_pausing_and_renaming_stay_open_at_any_stage() -> None:
    svc = _service("approved")
    updated = await svc.update_strategy("s1", StrategyUpdate(is_active=False, name="renamed"))
    assert updated.is_active is False
    assert updated.name == "renamed"
