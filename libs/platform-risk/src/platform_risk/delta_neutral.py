"""Delta-neutral funding — pure planning primitive (Lever #3, component 1).

The validated profit lever (see ``docs/research/2026-06-02-delta-neutral-build-plan.md``):
hold long spot + short perp, notional-matched, and collect funding. This module is the
**pure, dormant core** of that build — planning math only, with NO I/O, no clock, and no
live wiring. It is wired to nothing until the execution leg (component 2) is built and
greenlit. Design mirrors ``liquidation.py`` / ``sleeve_breaker.py``: frozen dataclasses +
pure functions, stdlib only.

Two jobs:
* **Funding-regime gate** — deploy a symbol only when its trailing annualised funding clears
  a floor (≈ rebalancing+fee cost + margin). Keeps capital flat in compressed-funding
  regimes (e.g. 2026) instead of churning fees for ~0 carry.
* **Notional-matched sizing** — size the long-spot and short-perp legs to equal notional so
  net delta ≈ 0 (the whole point — no directional exposure, just carry).
"""

from __future__ import annotations

from dataclasses import dataclass

#: Perpetual funding is exchanged every 8 hours → 3×/day. Annualisation factor for an
#: 8-hour funding rate. (Binance/most venues; 3 × 365.25.)
FUNDING_PERIODS_PER_YEAR: float = 3 * 365.25


@dataclass(frozen=True)
class FundingCandidate:
    """One symbol considered for the delta-neutral sleeve.

    * ``annualised_funding`` — trailing annualised funding rate (positive ⇒ shorts are paid,
      which is what the short-perp leg collects). Use :func:`annualise_funding_8h` to derive
      it from a raw 8h rate.
    * ``spot_price`` / ``perp_price`` — current marks for notional-matched sizing.
    * ``spot_yield`` — annualised yield the LONG spot leg earns on top of funding (staking /
      lending APY); additive and still delta-neutral. Default 0.0. Carried for RETURN accounting
      (:func:`total_carry_rate`); the deployment gate stays funding-based.
    """

    symbol: str
    annualised_funding: float
    spot_price: float
    perp_price: float
    spot_yield: float = 0.0


@dataclass(frozen=True)
class DeltaNeutralLeg:
    """A notional-matched long-spot / short-perp pair for one symbol.

    ``perp_qty`` is the magnitude of the SHORT perp leg (side is implied). With matched
    notionals, ``spot_qty·spot_price == perp_qty·perp_price == notional`` so net delta ≈ 0.
    """

    symbol: str
    spot_qty: float  # long
    perp_qty: float  # short (magnitude)
    notional: float  # per-leg target notional


def annualise_funding_8h(rate_8h: float) -> float:
    """Annualise an 8-hour funding rate (×3×365.25). Sign-preserving."""
    return rate_8h * FUNDING_PERIODS_PER_YEAR


def evaluate_funding_gate(*, annualised_funding: float, floor: float) -> bool:
    """Deploy iff trailing annualised funding strictly exceeds ``floor``.

    Strict ``>`` so a symbol exactly at the floor (no margin over costs) stays flat.

    NOTE: a single threshold churns when funding oscillates around ``floor`` — open/close
    fees (~18.6 bps RT) each crossing erase the carry. The 2026-06-13 carry-accrual replay
    measured this single-threshold gate at Sharpe 1.40 vs 2.65 always-on. Prefer
    :func:`evaluate_funding_gate_hysteresis` for the deployed sleeve.
    """
    return annualised_funding > floor


def evaluate_funding_gate_hysteresis(
    *, annualised_funding: float, deploy_floor: float, exit_floor: float, currently_held: bool
) -> bool:
    """Hysteresis funding gate: open high, exit low — kills around-the-floor churn.

    A FLAT symbol deploys only when funding clears the (higher) ``deploy_floor``; a symbol
    already HELD stays deployed until funding falls below the (lower) ``exit_floor``. Between
    the two thresholds the decision depends on the current state, so a symbol whose funding
    oscillates around ``deploy_floor`` is not repeatedly opened and closed (each round trip
    costs ~18.6 bps). Exiting only below ``exit_floor`` (e.g. 0) keeps the position through
    merely-low funding but flushes it on genuinely negative carry.

    Measured (2026-06-13 replay): deploy 3%/yr + exit 0%/yr restores book Sharpe to 2.68
    (vs 1.40 single-threshold, 2.65 always-on) while retaining negative-funding protection.
    """
    if exit_floor > deploy_floor:
        raise ValueError(f"exit_floor ({exit_floor}) must be <= deploy_floor ({deploy_floor})")
    floor = exit_floor if currently_held else deploy_floor
    return annualised_funding > floor


def build_funding_candidate(
    *,
    symbol: str,
    recent_funding_rates: list[float],
    spot_price: float,
    perp_price: float,
    min_observations: int = 1,
    spot_yield: float = 0.0,
) -> FundingCandidate | None:
    """Assemble a :class:`FundingCandidate` from a symbol's recent per-8h funding rates.

    Trailing annualised funding is the mean of ``recent_funding_rates`` annualised (via
    :func:`annualise_funding_8h`). Returns ``None`` — so the planner simply skips the
    symbol — when there is too little history (fewer than ``min_observations`` samples) or
    a non-positive price. Negative carry is NOT filtered here: it flows through with a
    negative ``annualised_funding`` and :func:`evaluate_funding_gate` decides deployment.
    """
    if len(recent_funding_rates) < max(1, min_observations):
        return None
    if spot_price <= 0 or perp_price <= 0:
        return None
    mean_rate = sum(recent_funding_rates) / len(recent_funding_rates)
    return FundingCandidate(
        symbol=symbol,
        annualised_funding=annualise_funding_8h(mean_rate),
        spot_price=spot_price,
        perp_price=perp_price,
        spot_yield=spot_yield,
    )


def size_matched_legs(*, symbol: str, notional: float, spot_price: float, perp_price: float) -> DeltaNeutralLeg:
    """Size long-spot + short-perp legs to equal ``notional`` (net delta ≈ 0)."""
    if notional <= 0:
        raise ValueError(f"notional must be positive, got {notional}")
    if spot_price <= 0:
        raise ValueError(f"spot_price must be positive, got {spot_price}")
    if perp_price <= 0:
        raise ValueError(f"perp_price must be positive, got {perp_price}")
    return DeltaNeutralLeg(
        symbol=symbol,
        spot_qty=notional / spot_price,
        perp_qty=notional / perp_price,
        notional=notional,
    )


def net_levered_carry(*, gross_carry: float, leverage: float, borrow_rate: float) -> float:
    """Expected annual carry at ``leverage``× net of borrow on the levered ``(L-1)`` notional.

    ``L·carry − (L−1)·borrow``. Leverage requires borrowing ``(L−1)·equity`` to hold the extra
    spot leg, so it ADDS value only when ``gross_carry > borrow_rate``; on sub-borrow carry the
    result is below the 1× carry (negative when ``carry`` is small). This is the *economic* gate
    for whether to lever at all — see :func:`effective_leverage`. (2026-06-16 leverage analysis.)
    """
    if leverage < 1.0:
        raise ValueError(f"leverage must be >= 1.0, got {leverage}")
    return leverage * gross_carry - (leverage - 1.0) * borrow_rate


def total_carry_rate(
    *,
    funding_rate: float,
    spot_yield: float,
    borrow_rate: float,
    leverage: float = 1.0,
    levered_spot_yield: bool = False,
) -> float:
    """Net annual carry on equity of the levered delta-neutral position INCLUDING spot-leg yield.

    Builds on :func:`net_levered_carry` (the funding leg net of borrow) and adds the yield the LONG
    spot leg earns (staking / lending APY) — additive and still delta-neutral (no directional risk).

    ``funding`` scales with leverage (the perp short notional is ``L·equity``). The spot yield scales
    with the *stakeable* spot notional: by default (``levered_spot_yield=False`` — the realistic CEX
    case) only the owned 1× base earns, because the borrowed spot is locked as margin collateral, so
    the yield adds a flat ``spot_yield``; with ``levered_spot_yield=True`` (LST-as-collateral, e.g.
    holding stETH that both collateralises the short and stakes) the whole ``L·equity`` spot earns,
    adding ``L·spot_yield``. At ``L=1`` both reduce to ``funding + spot_yield``.

    Note: in the CEX case spot yield does NOT change the *leverage* decision (it's a flat bonus, not
    amplified by leverage), so :func:`effective_leverage` should still gate on funding vs borrow there.
    """
    base = net_levered_carry(gross_carry=funding_rate, leverage=leverage, borrow_rate=borrow_rate)
    yield_mult = leverage if levered_spot_yield else 1.0
    return base + yield_mult * spot_yield


def max_safe_leverage(*, maintenance_margin_frac: float, basis_shock_frac: float, hard_cap: float = 5.0) -> float:
    """Largest leverage that survives an adverse basis shock without liquidating the short-perp leg.

    A delta-neutral position at leverage ``L`` backs its perp notional with ~``1/L`` margin, so an
    adverse perp move (basis blowout) of about ``1/L`` exhausts the buffer and liquidates the SHORT
    leg — even though the spot leg is up — under segregated margin (the conservative view). To
    survive a shock of ``basis_shock_frac`` while keeping ``maintenance_margin_frac`` in reserve,
    ``L ≤ 1 / (basis_shock_frac + maintenance_margin_frac)``. The result is also ``hard_cap``-bounded
    (default 5×): the 2026-06-16 ruin Monte Carlo showed cross-margin holds the hedge to ~5× and a
    severe basis blowout liquidates beyond it. Always ``>= 1.0``.
    """
    if maintenance_margin_frac < 0 or basis_shock_frac < 0:
        raise ValueError("maintenance_margin_frac and basis_shock_frac must be >= 0")
    if hard_cap < 1.0:
        raise ValueError(f"hard_cap must be >= 1.0, got {hard_cap}")
    denom = basis_shock_frac + maintenance_margin_frac
    cap_from_basis = float("inf") if denom <= 0 else 1.0 / denom
    return max(1.0, min(hard_cap, cap_from_basis))


def effective_leverage(*, target_leverage: float, gross_carry: float, borrow_rate: float, max_leverage: float) -> float:
    """The leverage to actually apply: lever toward ``target_leverage`` only when carry beats
    borrow, clamped to ``max_leverage`` (typically :func:`max_safe_leverage`).

    Returns ``1.0`` (unlevered) when ``gross_carry <= borrow_rate`` — levering sub-borrow carry
    destroys value (:func:`net_levered_carry` ≤ the 1× carry), so in compressed-funding regimes the
    sleeve stays at 1×. Otherwise the applied leverage is ``min(target_leverage, max_leverage)``,
    floored at 1.0. This is the policy the sleeve runner uses to convert a live book-carry reading
    plus a safe cap into the ``leverage`` it passes to :func:`plan_delta_neutral_book`.
    """
    if target_leverage < 1.0:
        raise ValueError(f"target_leverage must be >= 1.0, got {target_leverage}")
    if max_leverage < 1.0:
        raise ValueError(f"max_leverage must be >= 1.0, got {max_leverage}")
    if gross_carry <= borrow_rate:
        return 1.0
    return max(1.0, min(target_leverage, max_leverage))


def plan_delta_neutral_book(
    *,
    equity: float,
    candidates: list[FundingCandidate],
    floor: float,
    exit_floor: float | None = None,
    held_symbols: tuple[str, ...] | list[str] = (),
    leverage: float = 1.0,
) -> list[DeltaNeutralLeg]:
    """Plan the sleeve: gate each candidate on funding, then equal-weight ``leverage·equity``
    across the survivors as per-leg notional and size notional-matched legs.

    ``floor`` is the deploy threshold. When ``exit_floor`` is given, the gate is HYSTERETIC:
    a symbol in ``held_symbols`` stays deployed until its funding falls below ``exit_floor``,
    while a flat symbol still needs to clear ``floor`` — this avoids the around-the-floor
    churn that erodes carry (see :func:`evaluate_funding_gate_hysteresis`). When ``exit_floor``
    is ``None`` the behaviour is the original single-threshold gate (``held_symbols`` ignored),
    preserving backward compatibility.

    ``leverage`` (default 1.0 = unlevered) scales the per-leg target notional: at ``L`` the book
    holds ``L·equity`` long-spot + ``L·equity`` short-perp (net delta ≈ 0 still), funded by
    ``equity`` capital plus ``(L−1)·equity`` borrowed for the extra spot leg. Pass a SAFE,
    borrow-aware ``L`` derived from :func:`effective_leverage` / :func:`max_safe_leverage` — this
    primitive only applies the number; the borrow cost (:func:`net_levered_carry`) and basis-blowout
    liquidation cap live in those policy helpers, keeping the sizing pure.

    Returns an empty list when no candidate clears its gate (compressed-funding regime ⇒ sit
    flat). Pure: deterministic in its inputs, no side effects.
    """
    if leverage < 1.0:
        raise ValueError(f"leverage must be >= 1.0, got {leverage}")
    held = set(held_symbols)
    if exit_floor is None:
        deployed = [
            c for c in candidates if evaluate_funding_gate(annualised_funding=c.annualised_funding, floor=floor)
        ]
    else:
        deployed = [
            c
            for c in candidates
            if evaluate_funding_gate_hysteresis(
                annualised_funding=c.annualised_funding,
                deploy_floor=floor,
                exit_floor=exit_floor,
                currently_held=c.symbol in held,
            )
        ]
    if not deployed:
        return []
    per_leg_notional = (leverage * equity) / len(deployed)
    return [
        size_matched_legs(
            symbol=c.symbol,
            notional=per_leg_notional,
            spot_price=c.spot_price,
            perp_price=c.perp_price,
        )
        for c in deployed
    ]


@dataclass(frozen=True)
class DeltaNeutralPosition:
    """Current paired holding for one symbol.

    * ``spot_qty`` — base units held LONG on spot (>= 0).
    * ``perp_qty`` — base units held SHORT on perp, as a magnitude (>= 0).
    """

    symbol: str
    spot_qty: float
    perp_qty: float


@dataclass(frozen=True)
class DeltaNeutralOrder:
    """One leg of a rebalance toward the target book (a venue-tagged order intent).

    The execution leg translates this into a venue-specific ``OrderRequest``.
    * ``leg`` — ``"spot"`` or ``"perp"``.
    * ``side`` — ``"buy"`` / ``"sell"``. Spot: buy = increase long, sell = reduce.
      Perp (short): sell = open/increase short, buy = reduce/cover short.
    * ``qty`` — base units, > 0.
    * ``reason`` — ``"open"`` | ``"close"`` | ``"rebalance"``.
    """

    symbol: str
    leg: str
    side: str
    qty: float
    reason: str


def _leg_order(
    symbol: str, leg: str, cur: float, tgt: float, min_trade_frac: float, *, perp: bool
) -> DeltaNeutralOrder | None:
    """At most one order to move ``cur`` qty toward ``tgt`` qty on one leg.

    Skips trades smaller than ``min_trade_frac`` of the reference qty (no-trade band).
    """
    delta = tgt - cur
    ref = tgt if tgt > 0 else cur
    if ref <= 0 or abs(delta) < min_trade_frac * ref:
        return None
    reason = "open" if cur == 0 else "close" if tgt == 0 else "rebalance"
    # spot: buy increases the long; perp is SHORT so sell increases it (buy covers).
    side = ("sell" if delta > 0 else "buy") if perp else ("buy" if delta > 0 else "sell")
    return DeltaNeutralOrder(symbol=symbol, leg=leg, side=side, qty=abs(delta), reason=reason)


def plan_rebalance(
    *,
    target: list[DeltaNeutralLeg],
    current: list[DeltaNeutralPosition],
    min_trade_frac: float = 0.1,
) -> list[DeltaNeutralOrder]:
    """Order intents to move the CURRENT paired book to the TARGET book.

    Both legs (long spot + short perp) are sized to the same notional, so under normal
    drift they barely move — the no-trade band (``min_trade_frac`` of the reference qty)
    suppresses churn. New target symbols **open** (matched legs); symbols held but no longer
    in target (e.g. funding fell below the gate) fully **close**. Pure: deterministic, no I/O.
    """
    tgt_spot = {leg.symbol: leg.spot_qty for leg in target}
    tgt_perp = {leg.symbol: leg.perp_qty for leg in target}
    cur_spot = {p.symbol: p.spot_qty for p in current}
    cur_perp = {p.symbol: p.perp_qty for p in current}
    out: list[DeltaNeutralOrder] = []
    for sym in sorted(set(tgt_spot) | set(cur_spot)):
        so = _leg_order(sym, "spot", cur_spot.get(sym, 0.0), tgt_spot.get(sym, 0.0), min_trade_frac, perp=False)
        po = _leg_order(sym, "perp", cur_perp.get(sym, 0.0), tgt_perp.get(sym, 0.0), min_trade_frac, perp=True)
        if so is not None:
            out.append(so)
        if po is not None:
            out.append(po)
    return out
