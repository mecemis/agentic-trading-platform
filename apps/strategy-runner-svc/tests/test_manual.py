"""Closing a paper position by hand: through the risk gate, once, at a fresh price.

The operator closes one strategy's position from the dashboard. The runner
prices it at the symbol's newest closed 1m bar, sends a close for the whole
quantity to the risk gate and publishes only an approved verdict, exactly as
it does for a strategy's own exit. The intent id is fixed by strategy, symbol
and bar, and the close is claimed before anything is sent, so a double click
closes once.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from strategy_runner_svc.decision import Bar
from strategy_runner_svc.manual import close_position
from strategy_runner_svc.store import Barriers, InMemoryRunnerStore
from strategy_runner_svc.tick import Position, RunnerDeps

from platform_risk.contracts import RiskCheckResult, RiskRequest, RiskResponse

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 22, 10, 0, 30, tzinfo=UTC)
SID, SYMBOL = "trend-v1", "BTC-USDT"


def _minute_bars(last_open: datetime, close: float = 45_000.0) -> list[Bar]:
    return [
        Bar(open_time=last_open - timedelta(minutes=1), open=close, high=close, low=close, close=close, volume=1.0),
        Bar(open_time=last_open, open=close, high=close + 5, low=close - 5, close=close, volume=1.0),
    ]


class Fakes:
    def __init__(self) -> None:
        # The 09:59 bar closed at 10:00:00, 30 s before NOW.
        self.bars = _minute_bars(datetime(2026, 12, 22, 9, 59, tzinfo=UTC))
        self.position: Position | None = Position(side="long", quantity=0.25)
        self.verdict = "approved"
        self.requests: list[RiskRequest] = []
        self.published: list[tuple[str, Any]] = []
        self.bars_asked: list[tuple[str, str, int]] = []
        self.store = InMemoryRunnerStore()

    async def _none(self, *_: Any) -> Any:
        return None

    async def closed_bars(self, symbol: str, interval: str, limit: int) -> list[Bar]:
        self.bars_asked.append((symbol, interval, limit))
        return self.bars

    async def position_of(self, strategy_id: str, symbol: str) -> Position | None:
        return self.position

    async def evaluate(self, request: RiskRequest) -> RiskResponse:
        self.requests.append(request)
        if self.verdict == "approved":
            return RiskResponse(
                verdict="approved", checks_passed=[RiskCheckResult(check_name="kill_switch", passed=True)]
            )
        return RiskResponse(
            verdict="rejected", checks_failed=[RiskCheckResult(check_name="kill_switch", passed=False, reason="on")]
        )

    async def publish(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))

    def deps(self) -> RunnerDeps:
        async def equity() -> float:
            return 100_000.0

        async def approved() -> list[dict[str, Any]]:
            return []

        return RunnerDeps(
            approved_strategies=approved,
            strategy=self._none,
            closed_bars=self.closed_bars,
            position_of=self.position_of,
            paper_equity=equity,
            evaluate=self.evaluate,
            publish=self.publish,
            store=self.store,
            now=lambda: NOW,
        )


@pytest.fixture()
def fakes() -> Fakes:
    return Fakes()


async def _close(fakes: Fakes) -> Any:
    return await close_position(fakes.deps(), strategy_id=SID, symbol=SYMBOL, actor="alice")


async def test_a_manual_close_sells_the_whole_long_through_the_gate(fakes: Fakes) -> None:
    await fakes.store.set_barriers(SID, Barriers(side="long", stop_loss=40_000.0, take_profit=None))

    result = await _close(fakes)

    assert result.verdict == "approved"
    [request] = fakes.requests
    assert (request.direction, request.quantity, request.strategy_id) == ("close_long", Decimal("0.25"), SID)
    assert request.notional_value == Decimal("0.25") * Decimal("45000.0")
    [(subject, envelope)] = fakes.published
    assert subject == "signals.paper.intent.approved.BTC-USDT"
    assert envelope.payload["direction"] == "close_long"
    assert envelope.payload["intent_id"] == result.intent_id
    assert await fakes.store.barriers(SID) is None
    assert fakes.bars_asked == [(SYMBOL, "1m", 2)]
    [record] = await fakes.store.recent_manual(SID, 10)
    assert (record.actor, record.verdict, record.direction) == ("alice", "approved", "close_long")


async def test_a_short_is_bought_back(fakes: Fakes) -> None:
    fakes.position = Position(side="short", quantity=1.5)

    await _close(fakes)

    [request] = fakes.requests
    assert (request.direction, request.quantity) == ("close_short", Decimal("1.5"))


async def test_a_repeated_manual_close_publishes_once(fakes: Fakes) -> None:
    first = await _close(fakes)
    second = await _close(fakes)

    assert first.verdict == "approved"
    assert second.verdict == "duplicate"
    assert len(fakes.published) == 1
    assert len(fakes.requests) == 1


async def test_a_manual_close_without_a_fresh_price_is_refused(fakes: Fakes) -> None:
    # Newest bar opened 09:57, closed 09:58: 2.5 minutes old.
    fakes.bars = _minute_bars(datetime(2026, 12, 22, 9, 57, tzinfo=UTC))

    result = await _close(fakes)

    assert result.verdict == "refused"
    assert "no fresh" in (result.detail or "")
    assert fakes.requests == [] and fakes.published == []


async def test_nothing_to_close_is_reported(fakes: Fakes) -> None:
    fakes.position = None

    result = await _close(fakes)

    assert result.verdict == "no_position"
    assert fakes.requests == []


async def test_a_rejected_manual_close_publishes_nothing_and_keeps_the_barriers(fakes: Fakes) -> None:
    fakes.verdict = "rejected"
    await fakes.store.set_barriers(SID, Barriers(side="long", stop_loss=40_000.0, take_profit=None))

    result = await _close(fakes)

    assert (result.verdict, result.detail) == ("rejected", "on")
    assert fakes.published == []
    assert await fakes.store.barriers(SID) is not None
