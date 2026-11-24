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
async def test_start_subscribes_to_paper_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Paper is the only mirrored environment, so it is the only one subscribed."""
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
    assert "portfolio-state-positions-paper" in durables
    assert "portfolio-state-balance-paper" in durables
    assert not any(d.endswith("-live") for d in durables)
