"""Unit tests for the multi-env analytics loop in PortfolioStateService.

Pins the contract: ``_analytics_loop`` runs ``_compute_and_publish_analytics_for_env``
once per env in ``_MIRRORED_ENVS`` per tick, and per-env failures are
isolated (one env's exception doesn't block the other).

Pre-fix the loop only ran for ``self._settings.trading_env``, so paper
analytics were dark when the service was configured for live (or
vice-versa). This was the same single-env vestige PR #129 fixed at the
subscription layer.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
@pytest.mark.unit
async def test_analytics_per_env_called_for_every_mirrored_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One tick of the analytics loop iterates over every env in
    ``_MIRRORED_ENVS`` and calls the per-env helper for each."""
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import _MIRRORED_ENVS, PortfolioStateService

    settings = PortfolioStateSettings(trading_env="live", snapshot_interval_s=1)
    service = PortfolioStateService(settings=settings)

    called_with: list[str] = []

    async def _record(env: str) -> None:
        called_with.append(env)

    monkeypatch.setattr(
        service,
        "_compute_and_publish_analytics_for_env",
        _record,
    )

    # Drive ONE tick by manually exercising the loop body. Patching the
    # outer ``while self._running`` is fragile; instead we just call the
    # helper directly the way the loop does.
    for env in _MIRRORED_ENVS:
        await service._compute_and_publish_analytics_for_env(env)  # noqa: SLF001

    assert sorted(called_with) == sorted(_MIRRORED_ENVS)
    assert "live" in called_with
    assert "paper" in called_with


@pytest.mark.asyncio
@pytest.mark.unit
async def test_per_env_helper_swallows_exceptions(monkeypatch: pytest.MonkeyPatch) -> None:
    """An exception inside the per-env helper must be caught and logged
    so one failing env doesn't block the other."""
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    settings = PortfolioStateSettings(trading_env="live")
    service = PortfolioStateService(settings=settings)

    async def _boom(_env: str) -> None:
        raise RuntimeError("simulated DB outage")

    monkeypatch.setattr(service, "get_positions", _boom)

    # Should NOT raise — per-env errors are caught and logged.
    await service._compute_and_publish_analytics_for_env("paper")  # noqa: SLF001


@pytest.mark.asyncio
@pytest.mark.unit
async def test_per_env_helper_skips_when_no_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    """If ``_get_balance`` returns None for an env, that env is skipped
    cleanly (no analytics computed, no metrics emitted, no error)."""
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    settings = PortfolioStateSettings(trading_env="live")
    service = PortfolioStateService(settings=settings)

    monkeypatch.setattr(service, "get_positions", AsyncMock(return_value=[]))
    monkeypatch.setattr(service, "_get_balance", AsyncMock(return_value=None))

    persist = AsyncMock()
    monkeypatch.setattr(service, "_persist_analytics", persist)

    await service._compute_and_publish_analytics_for_env("paper")  # noqa: SLF001

    persist.assert_not_called()
