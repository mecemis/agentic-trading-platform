"""Watchdog auto-close — pure intent-builders for the close path.

`build_close_request` constructs the RiskRequest the watchdog POSTs to
risk-engine. `build_approved_payload` constructs the NATS payload the
watchdog publishes on `signals.{env}.intent.approved.{symbol}` once
risk-engine approves the close.

Both are pure (clock and trace_id injected). I/O lives in scheduler.py.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, cast

from platform_events.envelope import TradingEnv
from platform_events.payloads.signals import SignalIntentApprovedPayload
from platform_risk.contracts import RiskDirection, RiskRequest

if TYPE_CHECKING:
    from datetime import datetime

    from portfolio_state_svc.watchdog.models import OpenPositionView


def build_close_request(
    *,
    position: OpenPositionView,
    trace_id: str,
) -> RiskRequest:
    """Construct the synthetic close intent for the risk-engine HTTP gate.

    `direction` is `close_long` if the position is long, `close_short` if
    short. `notional_value` is `quantity * current_price`, falling back
    to `quantity * avg_entry_price` when current_price is zero (which
    can happen on freshly-opened positions before mark-to-market lands).

    Raises ValueError if the position is flat or zero quantity — the
    caller should never reach this with a non-violating position.
    """
    if position.quantity <= 0:
        raise ValueError("cannot build close request for zero-quantity position")
    if position.side not in ("long", "short"):
        raise ValueError(f"cannot close position with side={position.side!r}")

    direction: RiskDirection = "close_long" if position.side == "long" else "close_short"
    price = position.current_price if position.current_price > 0 else position.avg_entry_price
    notional = abs(position.quantity * price)
    if notional <= 0:
        raise ValueError("cannot build close request with zero notional")

    return RiskRequest(
        symbol=position.symbol,
        direction=direction,
        strategy_id=position.strategy_id,
        quantity=Decimal(str(position.quantity)),
        notional_value=Decimal(str(notional)),
        environment=cast("TradingEnv", position.environment),
        trace_id=trace_id,
        # V3: the position knows its own venue, so the flatten names it exactly.
        # V1 had to guess from symbol shape here because positions were not
        # keyed by venue — a guess that would have flattened on the wrong
        # exchange the moment a second venue was armed.
        venue=position.venue,
    )


def build_approved_payload(
    *,
    request: RiskRequest,
    intent_id: str,
    risk_checks_passed: list[str],
    now: datetime,
) -> SignalIntentApprovedPayload:
    """Construct the NATS payload for execution-svc to consume."""
    return SignalIntentApprovedPayload(
        intent_id=intent_id,
        symbol=request.symbol,
        direction=request.direction,
        strategy_id=request.strategy_id,
        quantity=request.quantity,
        notional_value=request.notional_value,
        risk_checks_passed=risk_checks_passed,
        venue=request.venue,
        approved_at=now,
    )
