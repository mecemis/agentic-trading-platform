"""Unit tests for PortfolioStateService.start() subscription wiring.

Pins the cross-env subscription contract: portfolio-state-svc subscribes
to position+balance subjects for BOTH paper AND live, regardless of the
service's primary trading_env. Without this guarantee, paper rows in
``portfolio.positions`` go stale when the service is configured for live
(or vice versa) — see
docs/runbooks/supervised-testnet-run-3-relaxed-caps.md §F1 for the
incident that motivated the fix.
"""

from __future__ import annotations

from typing import Any

import pytest


class _RecordingBus:
    """Minimal NATS bus stub that records subscribe calls."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def subscribe(
        self,
        subject: str,
        durable: str,
        handler: Any,
        *,
        stream: str | None = None,
        deliver_policy: str = "new",
    ) -> None:
        self.calls.append(
            {
                "subject": subject,
                "durable": durable,
                "stream": stream,
                "deliver_policy": deliver_policy,
            }
        )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_start_subscribes_to_both_paper_and_live(monkeypatch: pytest.MonkeyPatch) -> None:
    """``start()`` subscribes to position+balance subjects for both envs.

    The check is on subjects + durables, not on order or extra fields.
    Both paper and live position subjects must be present, plus both
    balance subjects, each with the env-specific durable name expected
    by the existing JetStream consumers.
    """
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    bus = _RecordingBus()

    monkeypatch.setattr(
        "portfolio_state_svc.service.get_nats",
        lambda: bus,
    )

    settings = PortfolioStateSettings(trading_env="live")
    service = PortfolioStateService(settings=settings)

    # ``_ensure_initial_balance`` and ``_analytics_loop`` need a DB and
    # are out of scope for this test; stub them so ``start()`` runs end
    # to end without infrastructure.
    async def _noop_ensure(_env: str) -> None:
        return None

    async def _noop_loop() -> None:
        return None

    monkeypatch.setattr(service, "_ensure_initial_balance", _noop_ensure)
    monkeypatch.setattr(service, "_analytics_loop", _noop_loop)

    try:
        await service.start()
    finally:
        await service.stop()

    subjects = {(c["subject"], c["durable"]) for c in bus.calls}

    expected = {
        (
            "portfolio.live.position.updated.>",
            "portfolio-state-positions-live",
        ),
        (
            "portfolio.paper.position.updated.>",
            "portfolio-state-positions-paper",
        ),
        (
            "portfolio.live.balance.updated",
            "portfolio-state-balance-live",
        ),
        (
            "portfolio.paper.balance.updated",
            "portfolio-state-balance-paper",
        ),
    }
    missing = expected - subjects
    assert not missing, f"missing subscriptions: {missing}; got {subjects}"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_start_subscribes_to_both_envs_when_primary_is_paper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cross-env subscription is independent of the primary trading_env."""
    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.service import PortfolioStateService

    bus = _RecordingBus()

    monkeypatch.setattr(
        "portfolio_state_svc.service.get_nats",
        lambda: bus,
    )

    settings = PortfolioStateSettings(trading_env="paper")
    service = PortfolioStateService(settings=settings)

    async def _noop_ensure(_env: str) -> None:
        return None

    async def _noop_loop() -> None:
        return None

    monkeypatch.setattr(service, "_ensure_initial_balance", _noop_ensure)
    monkeypatch.setattr(service, "_analytics_loop", _noop_loop)

    try:
        await service.start()
    finally:
        await service.stop()

    durables = {c["durable"] for c in bus.calls}
    assert "portfolio-state-positions-live" in durables
    assert "portfolio-state-positions-paper" in durables
    assert "portfolio-state-balance-live" in durables
    assert "portfolio-state-balance-paper" in durables
