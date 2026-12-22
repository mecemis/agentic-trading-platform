"""One tick: every approved strategy, its newest closed bar, at most one intent, through the risk gate.

The runner reads approved strategies from the registry, the strategy's
closed bars from market-data and its paper position from portfolio-state. An
intent goes to ``POST /risk/evaluate``; only an approved verdict is published
on ``signals.paper.intent.approved.{symbol}``, which paper-execution fills.
Each (strategy, bar) is decided once.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from strategy_runner_svc.decision import Bar
from strategy_runner_svc.store import Barriers, InMemoryRunnerStore
from strategy_runner_svc.tick import Position, RunnerDeps, run_tick

from platform_risk.contracts import RiskCheckResult, RiskRequest, RiskResponse

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 22, 10, 0, 30, tzinfo=UTC)
#: Rising prices: momentum goes long (price > SMA50, MACD > 0, RSI below a high ceiling).
RISING = [100 + i * 0.5 + (i % 3) * 0.3 for i in range(120)]


def _strategy(**over: Any) -> dict[str, Any]:
    return {
        "strategy_id": "my-momentum-v1",
        "family": "momentum",
        "version_major": 1,
        "version_minor": 0,
        "version_patch": 0,
        "parameters": {"rsi_upper": 101.0},
        "symbols": ["BTC-USDT"],
        "intervals": ["1h"],
        "current_stage": "approved",
        "is_active": True,
        "max_allocation_pct": 10.0,
        **over,
    }


def _bars(closes: list[float], *, last_closed_at: datetime = NOW - timedelta(seconds=30)) -> list[Bar]:
    first_open = last_closed_at - timedelta(hours=len(closes))
    return [
        Bar(open_time=first_open + timedelta(hours=i), open=c, high=c + 1, low=c - 1, close=c, volume=1000.0)
        for i, c in enumerate(closes)
    ]


class Fakes:
    def __init__(self) -> None:
        self.strategies = [_strategy()]
        self.bars = _bars(RISING)
        self.position: Position | None = None
        self.equity = 100_000.0
        self.verdict = "approved"
        self.risk_requests: list[RiskRequest] = []
        self.published: list[tuple[str, Any]] = []
        self.store = InMemoryRunnerStore()
        #: The registry by id, for strategies the runner holds a position for but that left approved.
        self.registry: dict[str, dict[str, Any]] = {}

    async def strategy(self, strategy_id: str) -> dict[str, Any] | None:
        return self.registry.get(strategy_id)

    async def approved_strategies(self) -> list[dict[str, Any]]:
        return self.strategies

    async def closed_bars(self, symbol: str, interval: str, limit: int) -> list[Bar]:
        return self.bars

    async def position_of(self, strategy_id: str, symbol: str) -> Position | None:
        return self.position

    async def paper_equity(self) -> float:
        return self.equity

    async def evaluate(self, request: RiskRequest) -> RiskResponse:
        self.risk_requests.append(request)
        if self.verdict == "approved":
            return RiskResponse(
                verdict="approved", checks_passed=[RiskCheckResult(check_name="kill_switch", passed=True)]
            )
        return RiskResponse(
            verdict="rejected", checks_failed=[RiskCheckResult(check_name="max_drawdown", passed=False, reason="dd")]
        )

    async def publish(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))

    def deps(self) -> RunnerDeps:
        return RunnerDeps(
            approved_strategies=self.approved_strategies,
            strategy=self.strategy,
            closed_bars=self.closed_bars,
            position_of=self.position_of,
            paper_equity=self.paper_equity,
            evaluate=self.evaluate,
            publish=self.publish,
            store=self.store,
            now=lambda: NOW,
        )


@pytest.fixture()
def fakes() -> Fakes:
    return Fakes()


async def test_an_entry_signal_goes_through_the_risk_gate_and_is_published(fakes: Fakes) -> None:
    await run_tick(fakes.deps())

    [request] = fakes.risk_requests
    assert (request.symbol, request.direction, request.environment) == ("BTC-USDT", "long", "paper")
    assert request.strategy_id == "my-momentum-v1"
    # Sized at the strategy's max allocation of paper equity, at the bar's close.
    assert float(request.notional_value) == pytest.approx(10_000.0, rel=1e-6)
    assert float(request.quantity) == pytest.approx(10_000.0 / RISING[-1], rel=1e-6)
    [(subject, envelope)] = fakes.published
    assert subject == "signals.paper.intent.approved.BTC-USDT"
    assert envelope.payload["direction"] == "long"
    barriers = await fakes.store.barriers("my-momentum-v1")
    assert barriers is not None and barriers.side == "long" and barriers.stop_loss is not None


async def test_an_entry_never_exceeds_its_allocation_of_equity(fakes: Fakes) -> None:
    # The risk gate's position limit is the same share of equity; a float
    # product a hair over it would be refused. Quantity is cut to 8 decimals.
    fakes.equity = 100_000.0
    fakes.bars = _bars(RISING[:-1] + [RISING[-2] * 1.01])
    close = fakes.bars[-1].close
    await run_tick(fakes.deps())

    [request] = fakes.risk_requests
    assert request.quantity == request.quantity.quantize(Decimal("1e-8"))
    assert request.notional_value == request.quantity * Decimal(str(close))
    assert request.notional_value <= Decimal("10000")
    assert float(request.notional_value) <= 10_000.0
    assert Decimal("10000") - request.notional_value < Decimal(str(close)) * Decimal("1e-8")


async def test_the_same_bar_is_decided_once(fakes: Fakes) -> None:
    await run_tick(fakes.deps())
    await run_tick(fakes.deps())
    assert len(fakes.risk_requests) == 1
    assert len(fakes.store.decisions) == 1


async def test_the_intent_id_is_fixed_by_strategy_and_bar(fakes: Fakes) -> None:
    await run_tick(fakes.deps())
    first = fakes.published[0][1].payload["intent_id"]
    other = Fakes()
    await run_tick(other.deps())
    assert other.published[0][1].payload["intent_id"] == first


async def test_a_rejected_intent_is_recorded_and_not_published(fakes: Fakes) -> None:
    fakes.verdict = "rejected"
    await run_tick(fakes.deps())
    assert fakes.published == []
    [record] = fakes.store.decisions.values()
    assert (record.verdict, record.detail) == ("rejected", "dd")
    assert await fakes.store.barriers("my-momentum-v1") is None


async def test_a_stop_hit_closes_the_whole_position(fakes: Fakes) -> None:
    fakes.position = Position(side="long", quantity=0.25)
    await fakes.store.set_barriers("my-momentum-v1", Barriers("long", stop_loss=1_000.0, take_profit=None))

    await run_tick(fakes.deps())

    [request] = fakes.risk_requests
    assert (request.direction, float(request.quantity)) == ("close_long", 0.25)
    assert await fakes.store.barriers("my-momentum-v1") is None


async def test_barriers_of_a_position_that_is_gone_are_dropped(fakes: Fakes) -> None:
    # The watchdog or a manual close flattened it: the old stop must not close a new position.
    await fakes.store.set_barriers("my-momentum-v1", Barriers("short", stop_loss=1.0, take_profit=None))
    fakes.verdict = "rejected"
    await run_tick(fakes.deps())
    assert fakes.risk_requests[0].direction == "long"
    assert await fakes.store.barriers("my-momentum-v1") is None


async def test_a_stale_bar_is_not_traded(fakes: Fakes) -> None:
    # market-data stopped: the newest closed bar ended more than one interval ago.
    fakes.bars = _bars(RISING, last_closed_at=NOW - timedelta(hours=2))
    await run_tick(fakes.deps())
    assert fakes.risk_requests == []
    assert fakes.store.decisions == {}


async def test_no_signal_is_recorded_as_hold_without_an_intent(fakes: Fakes) -> None:
    fakes.bars = _bars([100.0] * 120)
    await run_tick(fakes.deps())
    assert fakes.risk_requests == []
    [record] = fakes.store.decisions.values()
    assert (record.action, record.verdict) == ("hold", None)


async def test_only_approved_active_strategies_with_a_supported_definition_run(fakes: Fakes) -> None:
    fakes.strategies = [
        _strategy(strategy_id="paused-v1", is_active=False),
        _strategy(strategy_id="pairs-v1", family="pairs_trading"),
        _strategy(strategy_id="shadow-v1", current_stage="shadow"),
    ]
    await run_tick(fakes.deps())
    assert fakes.risk_requests == []
    assert fakes.store.decisions == {}


async def test_one_failing_strategy_does_not_stop_the_others(fakes: Fakes) -> None:
    calls: list[str] = []

    async def flaky_bars(symbol: str, interval: str, limit: int) -> list[Bar]:
        calls.append(symbol)
        if symbol == "ETH-USDT":
            raise RuntimeError("market-data down")
        return fakes.bars

    fakes.strategies = [_strategy(strategy_id="eth-v1", symbols=["ETH-USDT"]), _strategy()]
    deps = fakes.deps()
    deps = RunnerDeps(**{**deps.__dict__, "closed_bars": flaky_bars})

    summary = await run_tick(deps)

    assert calls == ["ETH-USDT", "BTC-USDT"]
    assert len(fakes.risk_requests) == 1
    assert summary.errors == 1


async def test_an_unreachable_risk_gate_is_recorded_and_nothing_is_published(fakes: Fakes) -> None:
    async def down(request: RiskRequest) -> RiskResponse:
        raise RuntimeError("risk-engine: connection refused")

    deps = RunnerDeps(**{**fakes.deps().__dict__, "evaluate": down})
    summary = await run_tick(deps)

    assert fakes.published == []
    [record] = fakes.store.decisions.values()
    assert record.verdict == "error"
    assert record.detail is not None and "connection refused" in record.detail
    assert summary.errors == 1


# --- A strategy that leaves trading while the runner holds its position ---


async def _hold_long(fakes: Fakes, *, stop: float | None = None) -> None:
    fakes.position = Position(side="long", quantity=0.25)
    await fakes.store.set_barriers("my-momentum-v1", Barriers("long", stop_loss=stop, take_profit=None))


async def test_a_paused_strategy_opens_nothing_but_its_stop_still_closes(fakes: Fakes) -> None:
    fakes.strategies = [_strategy(is_active=False)]
    await _hold_long(fakes, stop=1_000.0)

    await run_tick(fakes.deps())

    [request] = fakes.risk_requests
    assert (request.direction, float(request.quantity)) == ("close_long", 0.25)


async def test_a_paused_strategy_with_no_exit_on_the_bar_holds(fakes: Fakes) -> None:
    fakes.strategies = [_strategy(is_active=False)]
    await _hold_long(fakes)
    await run_tick(fakes.deps())
    assert fakes.risk_requests == []
    [record] = fakes.store.decisions.values()
    assert record.action == "hold"


async def test_a_paused_flat_strategy_is_skipped(fakes: Fakes) -> None:
    fakes.strategies = [_strategy(is_active=False)]
    summary = await run_tick(fakes.deps())
    assert fakes.risk_requests == []
    assert summary.skipped["my-momentum-v1"] == "paused"


async def test_a_retired_strategy_has_its_position_closed_on_the_next_bar(fakes: Fakes) -> None:
    fakes.strategies = []
    fakes.registry["my-momentum-v1"] = _strategy(current_stage="retired", is_active=False)
    await _hold_long(fakes)

    await run_tick(fakes.deps())

    [request] = fakes.risk_requests
    assert (request.direction, float(request.quantity)) == ("close_long", 0.25)
    [record] = fakes.store.decisions.values()
    assert record.reason == "retired"
    assert await fakes.store.barriers("my-momentum-v1") is None


async def test_a_retired_strategy_whose_position_is_gone_is_forgotten(fakes: Fakes) -> None:
    fakes.strategies = []
    fakes.registry["my-momentum-v1"] = _strategy(current_stage="retired", is_active=False)
    await fakes.store.set_barriers("my-momentum-v1", Barriers("long", stop_loss=None, take_profit=None))

    await run_tick(fakes.deps())

    assert fakes.risk_requests == []
    assert await fakes.store.barriers("my-momentum-v1") is None
