"""An operator's close of one paper position, on the runner's own intent path.

The dashboard asks; the runner does what it does for a strategy's exit: price
the position at a fresh closed bar, send a close for the whole quantity to the
risk gate, publish only an approved verdict, and forget the barriers. The
intent id is fixed by strategy, symbol and bar, and it is claimed before
anything is sent, so a double click inside one minute closes once.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from platform_risk.contracts import RiskRequest
from strategy_runner_svc.decision import Decision
from strategy_runner_svc.store import ManualClose
from strategy_runner_svc.tick import ENVIRONMENT, INTERVALS, RunnerDeps, _submit

#: Manual closes are priced on the symbol's 1m bars, whatever the strategy's interval.
PRICE_INTERVAL = "1m"
_MANUAL_NAMESPACE = uuid.UUID("0c3b6a7e-5d21-4f0e-9b8c-7a6e2d1f4b39")


@dataclass(frozen=True)
class ManualCloseResult:
    """``approved``/``rejected`` from the gate, or ``no_position``, ``refused``, ``duplicate``."""

    verdict: str
    detail: str | None
    intent_id: str | None


async def close_position(deps: RunnerDeps, *, strategy_id: str, symbol: str, actor: str) -> ManualCloseResult:
    """Close ``strategy_id``'s whole ``symbol`` position through the risk gate."""
    position = await deps.position_of(strategy_id, symbol)
    if position is None:
        return ManualCloseResult("no_position", f"{strategy_id} holds no {symbol} position", None)
    step, now = INTERVALS[PRICE_INTERVAL], deps.now()
    bars = [b for b in await deps.closed_bars(symbol, PRICE_INTERVAL, 2) if b.open_time + step <= now]
    if not bars or now - (bars[-1].open_time + step) > step:
        return ManualCloseResult("refused", f"no fresh closed {PRICE_INTERVAL} bar for {symbol}", None)
    bar = bars[-1]
    direction = "close_long" if position.side == "long" else "close_short"
    intent_id = str(uuid.uuid5(_MANUAL_NAMESPACE, f"manual|{strategy_id}|{symbol}|{bar.open_time.isoformat()}"))
    record = ManualClose(
        intent_id=intent_id,
        strategy_id=strategy_id,
        symbol=symbol,
        bar_open_time=bar.open_time,
        direction=direction,
        quantity=position.quantity,
        actor=actor,
    )
    if not await deps.store.claim_manual(record):
        return ManualCloseResult("duplicate", "this close was already sent", intent_id)
    quantity = Decimal(str(position.quantity))
    request = RiskRequest(
        symbol=symbol,
        direction=direction,  # type: ignore[arg-type]
        strategy_id=strategy_id,
        quantity=quantity,
        notional_value=quantity * Decimal(str(bar.close)),
        environment=ENVIRONMENT,
        trace_id=intent_id,
    )
    decision = Decision(action="close", direction=direction, reason=f"manual close by {actor}")
    try:
        verdict, detail = await _submit(deps, request, decision, bar)
    except Exception as e:
        await deps.store.finish_manual(intent_id, "error", str(e))
        raise
    await deps.store.finish_manual(intent_id, verdict, detail)
    if verdict == "approved":
        await deps.store.set_barriers(strategy_id, None)
    return ManualCloseResult(verdict, detail, intent_id)
