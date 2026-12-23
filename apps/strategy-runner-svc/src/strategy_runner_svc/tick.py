"""One runner tick over every approved strategy.

For each approved, active strategy: read its newest closed bars, decide once
for the newest bar, and turn an open or close into a risk request. Only an
approved verdict is published on ``signals.paper.intent.approved.{symbol}``,
which paper-execution fills; the intent id is fixed by strategy and bar, so a
repeat cannot fill twice. A bar that closed more than one interval ago is not
traded: the runner acts on the present, it does not replay what it missed.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Final, Literal

from platform_strategies.features import FEATURE_WINDOW_BARS
from platform_strategies.rules import bars_needed as rules_bars_needed

from platform_events.envelope import EventEnvelope
from platform_events.payloads.signals import SignalIntentApprovedPayload
from platform_events.subjects import Subjects
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from platform_risk.contracts import RiskRequest, RiskResponse
from strategy_runner_svc.decision import (
    RULES_FAMILY,
    Bar,
    Decision,
    Holding,
    UnsupportedStrategyError,
    check_supported,
    decide,
)
from strategy_runner_svc.store import Barriers, RunnerStore

logger = get_logger(__name__)

ENVIRONMENT: Final[Literal["paper"]] = "paper"
SOURCE = "strategy-runner-svc"
#: Largest page market-data serves; bounds a tsmom lookback.
MAX_BARS = 1500
#: Paper positions hold quantity to 8 decimals; an entry is cut down to it.
QUANTITY_STEP = Decimal("1e-8")
INTERVALS: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "4h": timedelta(hours=4),
    "1d": timedelta(days=1),
}
_INTENT_NAMESPACE = uuid.UUID("6f1d4c2a-8e0b-4b8a-9a51-2f7d3c9e0a11")


@dataclass(frozen=True)
class Position:
    side: str
    quantity: float


#: How the runner treats a strategy this tick.
#: ``trade``: approved and active. ``exits_only``: paused while holding, so its
#: stop, target and close signal still run but it opens nothing.
#: ``flatten``: left approved (retired) while holding: close on the next bar.
Mode = Literal["trade", "exits_only", "flatten"]


@dataclass(frozen=True)
class RunnerDeps:
    approved_strategies: Callable[[], Awaitable[list[dict[str, Any]]]]
    strategy: Callable[[str], Awaitable[dict[str, Any] | None]]
    closed_bars: Callable[[str, str, int], Awaitable[list[Bar]]]
    position_of: Callable[[str, str], Awaitable[Position | None]]
    paper_equity: Callable[[], Awaitable[float]]
    evaluate: Callable[[RiskRequest], Awaitable[RiskResponse]]
    publish: Callable[[str, EventEnvelope], Awaitable[None]]
    store: RunnerStore
    now: Callable[[], datetime]


@dataclass
class TickSummary:
    strategies: int = 0
    decided: int = 0
    intents: int = 0
    published: int = 0
    errors: int = 0
    skipped: dict[str, str] = field(default_factory=dict)


def intent_id_for(strategy_id: str, bar_open_time: datetime, direction: str) -> str:
    """Fixed by strategy, bar and direction: a repeat is the same intent to paper-execution."""
    return str(uuid.uuid5(_INTENT_NAMESPACE, f"{strategy_id}|{bar_open_time.isoformat()}|{direction}"))


def _mode(strategy: dict[str, Any], held: set[str]) -> tuple[Mode | None, str]:
    """How the strategy runs this tick, or None and why it does not."""
    holding = strategy.get("strategy_id") in held
    mode: Mode
    if strategy.get("current_stage") != PromotionStage.APPROVED:
        if not holding:
            return None, f"stage {strategy.get('current_stage')}"
        mode = "flatten"
    elif not strategy.get("is_active", True):
        if not holding:
            return None, "paused"
        mode = "exits_only"
    else:
        mode = "trade"
    if not strategy.get("symbols") or not strategy.get("intervals"):
        return None, "no symbol or interval"
    if strategy["intervals"][0] not in INTERVALS:
        return None, f"interval {strategy['intervals'][0]} is not run"
    if mode != "flatten":
        try:
            check_supported(strategy["family"], dict(strategy.get("parameters") or {}))
        except UnsupportedStrategyError as e:
            return None, str(e)
    return mode, mode


def _bars_needed(params: dict[str, Any], family: str = "") -> int:
    if family == RULES_FAMILY:
        return min(MAX_BARS, max(FEATURE_WINDOW_BARS, rules_bars_needed(params)))
    lookback = int(params.get("lookback_bars", 0) or 0)
    return min(MAX_BARS, max(FEATURE_WINDOW_BARS, lookback + 1))


async def _holding(deps: RunnerDeps, strategy_id: str, symbol: str) -> Holding | None:
    """The paper position with the barriers the runner set when it opened it."""
    position = await deps.position_of(strategy_id, symbol)
    barriers = await deps.store.barriers(strategy_id)
    if position is None or (barriers is not None and barriers.side != position.side):
        if barriers is not None:
            await deps.store.set_barriers(strategy_id, None)
            barriers = None
    if position is None:
        return None
    return Holding(
        side=position.side,
        quantity=position.quantity,
        stop_loss=barriers.stop_loss if barriers else None,
        take_profit=barriers.take_profit if barriers else None,
    )


async def _request(
    deps: RunnerDeps, strategy: dict[str, Any], bar: Bar, decision: Decision, holding: Holding | None
) -> RiskRequest | str:
    """The risk request for ``decision``, or why none can be built."""
    assert decision.direction is not None
    if decision.action == "close":
        if holding is None:
            return "nothing to close"
        quantity = Decimal(str(holding.quantity))
    else:
        equity = await deps.paper_equity()
        allocation = float(strategy.get("max_allocation_pct") or 0.0) / 100.0
        if equity <= 0 or allocation <= 0 or bar.close <= 0:
            return f"cannot size: equity {equity}, allocation {allocation}"
        # Rounded down so the notional never exceeds the allocation: the risk
        # gate's position limit is the same share of equity.
        budget = Decimal(str(equity)) * Decimal(str(allocation))
        quantity = (budget / Decimal(str(bar.close))).quantize(QUANTITY_STEP, rounding=ROUND_DOWN)
    return RiskRequest(
        symbol=strategy["symbols"][0],
        direction=decision.direction,  # type: ignore[arg-type]
        strategy_id=strategy["strategy_id"],
        strategy_version=(
            f"{strategy.get('version_major', 1)}.{strategy.get('version_minor', 0)}.{strategy.get('version_patch', 0)}"
        ),
        quantity=quantity,
        notional_value=quantity * Decimal(str(bar.close)),
        environment=ENVIRONMENT,
        trace_id=intent_id_for(strategy["strategy_id"], bar.open_time, decision.direction),
    )


async def _submit(deps: RunnerDeps, request: RiskRequest, decision: Decision, bar: Bar) -> tuple[str, str | None]:
    """Risk verdict, then publish if approved. Returns (verdict, detail)."""
    response = await deps.evaluate(request)
    if response.verdict != "approved":
        failed = response.checks_failed
        return response.verdict, (failed[0].reason or failed[0].check_name) if failed else None
    payload = SignalIntentApprovedPayload(
        intent_id=request.trace_id,
        symbol=request.symbol,
        direction=request.direction,
        strategy_id=request.strategy_id,
        quantity=request.quantity,
        notional_value=request.notional_value,
        risk_checks_passed=[c.check_name for c in response.checks_passed],
        approved_at=deps.now(),
    )
    envelope = EventEnvelope.create(
        event_type="signal.intent.approved",
        source=SOURCE,
        environment=ENVIRONMENT,
        payload=payload.model_dump(mode="json"),
        trace_id=request.trace_id,
    )
    await deps.publish(Subjects.INTENT_APPROVED.format(env=ENVIRONMENT, symbol=request.symbol), envelope)
    return "approved", None


async def run_strategy(deps: RunnerDeps, strategy: dict[str, Any], summary: TickSummary, mode: Mode = "trade") -> None:
    strategy_id, params = strategy["strategy_id"], dict(strategy.get("parameters") or {})
    symbol, interval = strategy["symbols"][0], strategy["intervals"][0]
    step, now = INTERVALS[interval], deps.now()
    bars = [
        b
        for b in await deps.closed_bars(symbol, interval, _bars_needed(params, strategy.get("family", "")))
        if b.open_time + step <= now
    ]
    if not bars or now - (bars[-1].open_time + step) > step:
        summary.skipped[strategy_id] = "no fresh closed bar"
        return
    bar = bars[-1]
    holding = await _holding(deps, strategy_id, symbol)
    if mode == "flatten":
        if holding is None:
            return
        decision = Decision(action="close", direction=f"close_{holding.side}", reason="retired")
    else:
        decision = decide(
            family=strategy["family"],
            params=params,
            bars=bars,
            holding=holding,
            strategy_id=strategy_id,
            symbol=symbol,
            entries=mode == "trade",
        )
    if not await deps.store.claim(strategy_id, bar.open_time, decision):
        return
    summary.decided += 1
    if decision.action == "hold":
        return
    request = await _request(deps, strategy, bar, decision, holding)
    if isinstance(request, str):
        await deps.store.finish(strategy_id, bar.open_time, intent_id=None, verdict="not_sent", detail=request)
        return
    summary.intents += 1
    try:
        verdict, detail = await _submit(deps, request, decision, bar)
    except Exception as e:
        # The bar stays claimed: a retry next tick could act on a stale bar.
        await deps.store.finish(strategy_id, bar.open_time, intent_id=request.trace_id, verdict="error", detail=str(e))
        raise
    await deps.store.finish(strategy_id, bar.open_time, intent_id=request.trace_id, verdict=verdict, detail=detail)
    if verdict != "approved":
        return
    summary.published += 1
    if decision.action == "open":
        await deps.store.set_barriers(
            strategy_id, Barriers(str(decision.direction), decision.stop_loss, decision.take_profit)
        )
    else:
        await deps.store.set_barriers(strategy_id, None)
    logger.info("runner_intent_published", strategy_id=strategy_id, direction=decision.direction, bar=bar.open_time)


async def _strategies(deps: RunnerDeps, held: set[str], summary: TickSummary) -> list[dict[str, Any]]:
    """The approved strategies, and those the runner holds a position for that left approved."""
    strategies = await deps.approved_strategies()
    listed = {s.get("strategy_id") for s in strategies}
    for strategy_id in sorted(held - listed):
        found = await deps.strategy(strategy_id)
        if found is None:
            summary.skipped[strategy_id] = "held, but not in the registry"
        else:
            strategies.append(found)
    return strategies


async def run_tick(deps: RunnerDeps) -> TickSummary:
    """Decide the newest closed bar of every strategy the runner trades or holds; one failure does not stop the rest."""
    summary = TickSummary()
    held = set(await deps.store.held_strategy_ids())
    for strategy in await _strategies(deps, held, summary):
        mode, why = _mode(strategy, held)
        if mode is None:
            summary.skipped[str(strategy.get("strategy_id"))] = why
            continue
        summary.strategies += 1
        try:
            await run_strategy(deps, strategy, summary, mode)
        except Exception as e:  # noqa: BLE001 — one strategy's failure is logged and the tick goes on
            summary.errors += 1
            logger.error("runner_strategy_failed", strategy_id=strategy.get("strategy_id"), error=repr(e))
    return summary
