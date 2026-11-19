"""Pure functions for trailing-stop state management.

The watchdog wraps these in DB queries. Keeping these pure makes them
trivially testable and reusable in the backtest engine.

High-water mark semantics:
  - For LONG positions: HWM = highest price seen since entry. Trail = HWM - distance.
  - For SHORT positions: HWM = lowest price seen since entry. Trail = HWM + distance.
  HWM never retreats. Trail follows it.

Two ways to express the distance:
  - ``trail_atr_mult`` x ``atr_at_entry`` — a FIXED distance in quote units.
    What strategies use: the ATR is a property of the entry bar, so the trail
    keeps the same absolute width for the life of the position.
  - ``trail_distance_bps`` — a PROPORTIONAL distance, bps of the current HWM.
    What the operator's manual orders use: "trail 2% behind the high" stays 2%
    however far the position runs, instead of silently tightening in percentage
    terms as price climbs away from entry. Also what a retail trader means by
    a "trailing stop" on an exchange (Binance's callbackRate works this way).

``trail_distance_bps`` wins when both are present.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Literal


def _dec_str(d: Decimal) -> str:
    """Serialize a Decimal to string without scientific notation or spurious decimal places.

    Decimals produced by arithmetic on integer-valued inputs (e.g. ``78000 - 2.0*500``)
    carry a fractional exponent (``77000.0``) that round-trips correctly but does not
    compare equal to ``"77000"``.  We normalize by stripping the ``.0`` when the value
    is whole.
    """
    if d == d.to_integral_value():
        return str(d.to_integral_value())
    return format(d, "f")


_BPS = Decimal(10_000)


def _distance(*, state: dict[str, Any], reference_price: Decimal, atr: Decimal | None) -> Decimal | None:
    """How far behind the HWM the trail sits, in quote units.

    ``trail_distance_bps`` is proportional to ``reference_price`` and takes
    precedence; otherwise fall back to the fixed ``trail_atr_mult × atr``.
    Returns None when the state carries neither — a malformed row we must not
    guess a stop price for.
    """
    bps = state.get("trail_distance_bps")
    if bps is not None:
        return reference_price * Decimal(str(bps)) / _BPS
    mult = state.get("trail_atr_mult")
    if mult is None or atr is None:
        return None
    return atr * Decimal(str(mult))


def _trail_from(*, side: Literal["long", "short"], anchor: Decimal, distance: Decimal) -> Decimal:
    return anchor - distance if side == "long" else anchor + distance


def initialize_trailing_state(
    *,
    side: Literal["long", "short"],
    entry_price: Decimal,
    now_iso: str,
    atr: Decimal | None = None,
    trail_atr_mult: float | None = None,
    trail_distance_bps: int | None = None,
) -> dict[str, Any]:
    """Build the initial trailing_stop_state JSONB for a new position.

    Trail starts one distance behind ``entry_price`` (below for long, above for
    short); HWM starts at entry_price. Supply EITHER ``trail_distance_bps`` or
    the ``atr``/``trail_atr_mult`` pair — see the module docstring for which is
    which. Raises ValueError when neither is usable, because a trailing stop
    with no distance is a stop that never fires.
    """
    state: dict[str, Any] = {
        "high_water_mark": str(entry_price),
        "trail_atr_mult": trail_atr_mult,
        "trail_distance_bps": trail_distance_bps,
        "activated_at_iso": now_iso,
        "atr_at_entry": str(atr) if atr is not None else None,
    }
    distance = _distance(state=state, reference_price=entry_price, atr=atr)
    if distance is None:
        raise ValueError("trailing state needs either trail_distance_bps or atr + trail_atr_mult")
    state["current_trail_price"] = _dec_str(_trail_from(side=side, anchor=entry_price, distance=distance))
    return state


def update_high_water_mark(
    *,
    state: dict[str, Any],
    side: Literal["long", "short"],
    current_price: Decimal,
    atr: Decimal | None = None,
) -> dict[str, Any]:
    """Return updated state with HWM advanced if current_price is favorable.

    Returns the SAME state object (no copy) when no update is needed — callers
    can use object-identity to skip a DB write on no-op ticks. A state with no
    usable distance is returned unchanged rather than guessed at.
    """
    hwm = Decimal(state["high_water_mark"])
    advanced = current_price > hwm if side == "long" else current_price < hwm
    if not advanced:
        return state
    # Distance is measured off the NEW high-water mark, so a bps trail widens
    # with the position instead of staying pinned to the entry price.
    distance = _distance(state=state, reference_price=current_price, atr=atr)
    if distance is None:
        return state
    new_state = dict(state)
    new_state["high_water_mark"] = _dec_str(current_price)
    new_state["current_trail_price"] = _dec_str(_trail_from(side=side, anchor=current_price, distance=distance))
    return new_state


def compute_trail_price(
    *,
    state: dict[str, Any],
    side: Literal["long", "short"],
    atr: Decimal | None = None,
) -> Decimal:
    """Compute the current trail price from state (used when ATR changes between ticks)."""
    hwm = Decimal(state["high_water_mark"])
    distance = _distance(state=state, reference_price=hwm, atr=atr)
    if distance is None:
        raise ValueError("trailing state has neither trail_distance_bps nor atr + trail_atr_mult")
    return _trail_from(side=side, anchor=hwm, distance=distance)


def reanchor_atr_trailing_state(
    *,
    state: dict[str, Any],
    side: Literal["long", "short"],
    entry_price: Decimal,
    current_price: Decimal,
    atr_pct_of_entry: Decimal,
) -> dict[str, Any] | None:
    """Rebuild an ATR-based trailing state around a sane distance.

    Returns None when the state must not be touched, which is the common case:
    a ``trail_distance_bps`` state is proportional by construction and cannot
    be mis-scaled, and a state with no ``atr_at_entry`` has no ATR to repair.

    Why this exists: ``atr_at_entry`` is snapshotted by strategy-decision-agent
    and on the live book it came out at 0.02%-0.2% of price — a 2x multiple of
    that is a stop tighter than a minute of normal movement, so the position
    exits on noise rather than on trend. This resets the ATR to the documented
    ``entry_price x 2.5%`` fallback that the multiplier was tuned against.

    The high-water mark is moved to whichever of the stored HWM and the current
    price is further in the position's favour. Positions whose trail was never
    advanced (the watchdog was not running) carry a stale HWM; the next tick
    would move it to the current price anyway, so doing it here just makes the
    repaired state self-consistent instead of correct-one-tick-later. It is
    also the conservative direction: the true peak can only be higher, which
    would make the trail tighter, not looser.
    """
    if state.get("trail_distance_bps") is not None:
        return None
    if state.get("atr_at_entry") is None:
        return None

    new_atr = entry_price * atr_pct_of_entry / Decimal(100)
    try:
        stored_hwm = Decimal(str(state["high_water_mark"]))
    except (InvalidOperation, KeyError, TypeError):
        stored_hwm = current_price
    hwm = max(stored_hwm, current_price) if side == "long" else min(stored_hwm, current_price)

    repaired = dict(state)
    repaired["atr_at_entry"] = _dec_str(new_atr)
    repaired["high_water_mark"] = _dec_str(hwm)
    distance = _distance(state=repaired, reference_price=hwm, atr=new_atr)
    if distance is None:
        return None
    repaired["current_trail_price"] = _dec_str(_trail_from(side=side, anchor=hwm, distance=distance))
    return repaired


def is_trail_breached(
    *,
    side: Literal["long", "short"],
    current_price: Decimal,
    trail_price: Decimal,
) -> bool:
    """Has the trail been touched? Treats touch (equality) as breach."""
    if side == "long":
        return current_price <= trail_price
    return current_price >= trail_price
