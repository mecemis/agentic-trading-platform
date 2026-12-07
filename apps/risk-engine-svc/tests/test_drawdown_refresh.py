"""Peak-equity / drawdown bookkeeping fed by the DrawdownTracker.

``drawdown_update`` is the pure core of ``RiskStateManager.refresh_drawdown``:
the peak only ratchets up, and drawdown is measured from it.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.main import start_drawdown_tracker
from risk_engine_svc.state import drawdown_update


@pytest.mark.unit
def test_first_reading_sets_peak_with_no_drawdown() -> None:
    assert drawdown_update(0.0, 100_000.0) == (100_000.0, 0.0)


@pytest.mark.unit
def test_new_high_raises_peak() -> None:
    assert drawdown_update(100_000.0, 105_000.0) == (105_000.0, 0.0)


@pytest.mark.unit
def test_reading_below_peak_keeps_peak_and_reports_drawdown() -> None:
    peak, dd = drawdown_update(100_000.0, 90_000.0)
    assert peak == 100_000.0
    assert dd == pytest.approx(10.0)


@pytest.mark.unit
def test_wiped_out_book_is_full_drawdown() -> None:
    peak, dd = drawdown_update(100_000.0, 0.0)
    assert peak == 100_000.0
    assert dd == pytest.approx(100.0)


@pytest.mark.unit
def test_no_equity_ever_seen_is_no_drawdown() -> None:
    assert drawdown_update(0.0, 0.0) == (0.0, 0.0)


@pytest.mark.unit
def test_lifespan_helper_starts_tracker_against_portfolio_state(monkeypatch: pytest.MonkeyPatch) -> None:
    created: dict[str, object] = {}
    instance = MagicMock()
    instance.start = AsyncMock()

    def fake_tracker(state_manager: object, portfolio_url: str, poll_interval_s: float) -> MagicMock:
        created.update(state_manager=state_manager, url=portfolio_url, interval=poll_interval_s)
        return instance

    monkeypatch.setattr("risk_engine_svc.main.DrawdownTracker", fake_tracker)
    cfg = RiskEngineSettings(portfolio_state_url="http://portfolio:9", drawdown_poll_interval_s=7.0)
    manager = object()

    import asyncio

    tracker = asyncio.run(start_drawdown_tracker(manager, cfg))  # type: ignore[arg-type]

    assert tracker is instance
    assert created == {"state_manager": manager, "url": "http://portfolio:9", "interval": 7.0}
    instance.start.assert_awaited_once_with(["paper"])
