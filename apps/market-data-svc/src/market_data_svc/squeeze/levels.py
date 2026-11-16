"""Where a squeeze row's trade would start, stop and end — as prices, not percentages.

The page already carries every ingredient: a last close, the symbol's own ATR,
the conditional move distribution, the level a break would cascade through, and
the window the excursion is measured over. What it never did was put them on one
axis, so an operator reading "typical 8.4%" had to do the arithmetic against a
price they were also reading off a different column.

This module does that arithmetic once, server-side, so the ranked table, the
detail drawer and the AI prompt all quote the same four numbers.

**Read the tradability note before treating this as a strategy.** Two studies
asked whether these rows are profitable and both said no:
``docs/research/2026-08-08-squeeze-profitability-h0.md`` (every exit policy
tested lost, edge/cost -6.18) and ``docs/research/2026-08-08-squeeze-confirmed-
entry.md`` (waiting for confirmation subtracts 120-237 bps). The levels here are
therefore built to be *honest about their own basis* rather than optimised:
every one of them is a restatement of something already measured on the row, and
the two findings above are what pin down two of the four choices.

**Entry is the signal close, not a break of the trigger level.** That is the
confirmed-entry result applied: entering at the signal close beat waiting for a
0.5/1.0-ATR confirmation by 120 bps and 237 bps respectively on the same trades.
The trigger level is still reported — it is what the trigger-proximity component
is measuring and it is worth seeing — but it is a landmark, not the entry.

**The stop is structural, with a measured floor.** The structural level is the
extreme AGAINST the direction over the same window the tape measures: a short
squeeze whose price makes a new 24-bar low has had its coil undone, by the
page's own arithmetic.

The floor under it has two parts, and both are numbers this repo measured rather
than chose. ``quiet_pct`` is the median excursion on bars where NO event fired —
a stop inside it sits where the tape goes anyway. **1 ATR is the harder
constraint**, because that is the exact stop distance the H0 study tested and
watched get taken out by noise before its +2-ATR target (33% win rate, edge/cost
-6.18). The floor is the wider of the two, so a plan can never propose the
distance already measured failing. Note the ordering: at the label's own
``max(2 x ATR, 5%)`` threshold, ``quiet_pct`` works out to ~0.70 ATR, so on a
normal-volatility symbol the ATR clause is the one that binds. When the floor
binds at all it is reported, not applied silently.

**Targets are the three numbers the expected-move column already shows**, turned
into prices from the entry: the qualifying threshold (what *defines* an event
here), the conditional median, and the conditional p75. Those percentages are
handed in rather than derived, because the two markets measure them
differently — crypto scales a panel-measured multiple by the symbol's own ATR,
equities measure the distribution from the symbol's own daily history — and
re-deriving one of them here would silently apply crypto multiples to a stock.

Every level carries a ``basis`` key rather than prose. The client owns the
wording in both catalogs; the server owns the arithmetic.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from market_data_svc.squeeze.logic import Direction

#: Basis keys. Stable identifiers the dashboard translates — never user-visible
#: prose, so a wording change never needs a service deploy.
BASIS_SIGNAL_CLOSE = "signal_close"
BASIS_TRIGGER = "trigger_break"
BASIS_WINDOW_EXTREME = "window_extreme"
BASIS_QUIET_FLOOR = "quiet_floor"
BASIS_EVENT_THRESHOLD = "event_threshold"
BASIS_TYPICAL = "conditional_typical"
BASIS_HIGH = "conditional_high"

#: The plan is stated for the primary forecast horizon. The 72h cell exists but
#: a second set of levels on the same row invites reading one against the other
#: as though they were alternatives; they are the same trade over a longer wait.
PLAN_HORIZON_HOURS = 24

#: The stop distance the H0 study measured losing: a 1-ATR stop against a 2-ATR
#: target won 33% of 1,716 clustered triggers and scored edge/cost -6.18. It is
#: a floor, not a recommendation — the study says a stop AT this distance fails,
#: so a plan must not propose one at or inside it. How far beyond is enough was
#: never measured, and this module does not pretend otherwise.
LOSING_STOP_ATR = 1.0


@dataclass(frozen=True)
class PlanLevel:
    """One price on the plan, and what it is a restatement of."""

    price: float
    #: Signed distance from the entry, in percent. Positive is toward the
    #: target regardless of direction, so a long-flush plan does not read as
    #: though its stop were the profitable side.
    pct_from_entry: float
    basis: str


@dataclass(frozen=True)
class TradePlan:
    """Entry, stop and targets for one row, all derived from measured numbers."""

    horizon_hours: int
    direction: Direction
    entry: PlanLevel
    stop: PlanLevel
    targets: tuple[PlanLevel, ...]
    #: The level a break would cascade through — the trigger-proximity block's
    #: own number. A landmark, deliberately NOT the entry (see the module docs).
    trigger: PlanLevel | None
    #: Stop distance as a multiple of this symbol's ATR. Reported because the
    #: H0 study's losing stop was exactly 1 ATR; anything at or under that is a
    #: known-failed distance on this data.
    stop_atr_multiple: float | None
    #: True when the structural stop was inside the quiet-bar distance and the
    #: floor pushed it out. Reported, never silent.
    stop_floor_applied: bool
    #: Reward-to-risk against the conditional median target. None when the stop
    #: and entry coincide.
    risk_reward: float | None


def _signed(entry: float, price: float, sign: int) -> float:
    """Distance from entry in percent, oriented so 'toward target' is positive."""
    if entry <= 0.0:
        return 0.0
    return round((price / entry - 1.0) * 100.0 * sign, 4)


def _positive(mapping: Mapping[str, Any], key: str) -> float | None:
    value = mapping.get(key)
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if number > 0.0 else None


def build_plan(
    *,
    last_close: float | None,
    atr_pct: float | None,
    direction: Direction,
    move: Mapping[str, Any] | None,
    trigger_price: float | None = None,
    invalidation_price: float | None = None,
    horizon: int = PLAN_HORIZON_HOURS,
) -> TradePlan | None:
    """The plan for one row, or None when the inputs cannot support one.

    ``move`` is the row's own expected-move cell for this horizon — the crypto
    one derived from ATR, the equity one measured from the symbol's own history.

    Returns None rather than a partial plan whenever the conditional move is
    unavailable: a plan with an entry and a stop but no target is not a smaller
    plan, it is a different and less honest object.
    """
    if not last_close or last_close <= 0.0 or not move:
        return None
    threshold_pct = _positive(move, "threshold_pct")
    typical_pct = _positive(move, "typical_pct")
    high_pct = _positive(move, "high_pct")
    quiet_pct = _positive(move, "quiet_pct")
    if threshold_pct is None or typical_pct is None or high_pct is None:
        return None
    # A symbol with no measurable quiet-bar travel gets no floor rather than a
    # zero-width one, which would collapse the stop onto the entry.
    quiet_pct = quiet_pct or 0.0

    sign = 1 if direction == "short" else -1
    entry = PlanLevel(price=round(last_close, 8), pct_from_entry=0.0, basis=BASIS_SIGNAL_CLOSE)

    # --- stop: structural first, then the measured noise floor ---------------
    # Two measured distances, wider wins: what an ordinary no-event bar travels
    # on this symbol, and the 1-ATR stop the H0 study watched fail. A stop inside
    # either is a stop this repo has already shown does not survive the tape.
    floor_pct = max(quiet_pct, LOSING_STOP_ATR * (atr_pct or 0.0))
    floor_price = last_close * (1.0 - sign * floor_pct / 100.0)
    structural = invalidation_price if invalidation_price and invalidation_price > 0.0 else None
    # ``inside`` means the structural level sits between the entry and the floor
    # — nearer than an ordinary bar travels, i.e. inside the noise.
    inside = structural is not None and (structural > floor_price if sign > 0 else structural < floor_price)
    if structural is None or inside:
        stop_price, floor_applied = floor_price, True
        stop_basis = BASIS_QUIET_FLOOR
    else:
        stop_price, floor_applied = structural, False
        stop_basis = BASIS_WINDOW_EXTREME

    stop = PlanLevel(
        price=round(stop_price, 8),
        pct_from_entry=_signed(last_close, stop_price, sign),
        basis=stop_basis,
    )

    atr_abs = (atr_pct or 0.0) / 100.0 * last_close
    stop_atr = abs(last_close - stop_price) / atr_abs if atr_abs > 0 else None

    # --- targets: the expected-move column, priced ---------------------------
    targets = tuple(
        PlanLevel(
            price=round(last_close * (1.0 + sign * pct / 100.0), 8),
            pct_from_entry=round(pct, 4),
            basis=basis,
        )
        for pct, basis in (
            (threshold_pct, BASIS_EVENT_THRESHOLD),
            (typical_pct, BASIS_TYPICAL),
            (high_pct, BASIS_HIGH),
        )
    )

    risk = abs(last_close - stop_price)
    reward = abs(targets[1].price - last_close)
    risk_reward = round(reward / risk, 2) if risk > 0 else None

    trigger = None
    if trigger_price and trigger_price > 0.0:
        trigger = PlanLevel(
            price=round(trigger_price, 8),
            pct_from_entry=_signed(last_close, trigger_price, sign),
            basis=BASIS_TRIGGER,
        )

    return TradePlan(
        horizon_hours=horizon,
        direction=direction,
        entry=entry,
        stop=stop,
        targets=targets,
        trigger=trigger,
        stop_atr_multiple=None if stop_atr is None else round(stop_atr, 2),
        stop_floor_applied=floor_applied,
        risk_reward=risk_reward,
    )


def _level_payload(level: PlanLevel) -> dict[str, Any]:
    return {"price": level.price, "pct_from_entry": level.pct_from_entry, "basis": level.basis}


def plan_payload(
    *,
    last_close: float | None,
    atr_pct: float | None,
    direction: Direction,
    move: Mapping[str, Any] | None,
    trigger_price: float | None = None,
    invalidation_price: float | None = None,
    horizon: int = PLAN_HORIZON_HOURS,
) -> dict[str, Any] | None:
    """API shape for one row's plan, or None when there is nothing to state."""
    plan = build_plan(
        last_close=last_close,
        atr_pct=atr_pct,
        direction=direction,
        move=move,
        trigger_price=trigger_price,
        invalidation_price=invalidation_price,
        horizon=horizon,
    )
    if plan is None:
        return None
    return {
        "horizon_hours": plan.horizon_hours,
        "direction": plan.direction,
        "entry": _level_payload(plan.entry),
        "stop": _level_payload(plan.stop),
        "targets": [_level_payload(t) for t in plan.targets],
        "trigger": None if plan.trigger is None else _level_payload(plan.trigger),
        "stop_atr_multiple": plan.stop_atr_multiple,
        "stop_floor_applied": plan.stop_floor_applied,
        "risk_reward": plan.risk_reward,
    }


def plan_from_evidence(
    evidence: dict[str, Any] | None,
    *,
    direction: Direction,
    move: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Build the plan from a persisted snapshot's evidence blob.

    The ranked table reads rows the hourly sweep wrote, so the plan has to be
    reconstructable from what was stored. Snapshots written before the anchors
    shipped simply carry no trigger/invalidation price and fall back to the
    quiet-bar floor for the stop — a thinner plan, not a wrong one.
    """
    if not evidence:
        return None
    features = evidence.get("features") or {}
    tape = evidence.get("tape") or {}
    return plan_payload(
        last_close=evidence.get("last_close"),
        atr_pct=features.get("atr_pct"),
        direction=direction,
        move=move,
        trigger_price=features.get("trigger_price"),
        invalidation_price=tape.get("invalidation_price"),
    )
