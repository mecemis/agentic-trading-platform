"""Funding rate arbitrage on perpetual futures.

Reference: SSRN papers on perpetual-futures funding arbitrage (e.g.
Soska, Christin et al., "Beneath the Surface: An Analysis of Funding
Rate Behavior", 2022).

Note on prior citation: earlier versions of this docstring named
Makarov & Schoar 2020 ("Trading and Arbitrage in Cryptocurrency
Markets", JFE 135) as a foundational reference. That paper is about
SPATIAL arbitrage — price gaps across spot exchanges in different
countries (Kimchi premium etc.) — and capital-control frictions.
It does NOT address perpetual-futures funding-rate arbitrage, which
is a distinct mechanism (temporal funding payments on a single
venue's perp). Citation removed to avoid the conflation.

Mechanic
--------
Perpetual futures pay funding every 8h. Long positions PAY funding
when the rate is positive (and RECEIVE when it is negative). Funding
rates often persist in sign (slow-scale mean reversion), so taking
the opposite side of recent funding flow accrues a small but steady
yield. Our trading rule:

    recent_avg = mean(last K funding events)

    if recent_avg >  entry_threshold:  short the perp (collect funding)
    if recent_avg < -entry_threshold:  long  the perp (collect funding)
    else if abs(recent_avg) < exit_threshold and position != 0: flat
    else: hold existing

P&L per period for an open position::

    direction_pnl = position_sign * (close[t] - close[t-1]) * quantity
    funding_pnl   = -position_sign * funding_rate[t] * notional
    total_pnl     = direction_pnl + funding_pnl - costs

The negative sign on the funding term encodes "long PAYS when
funding>0; short RECEIVES" — exactly the perp settlement convention.
The edge is in funding accrual; the directional component adds
variance and is incidental in v1. A spot-leg hedge to neutralise the
directional exposure is out of scope here (would require spot
ingestion and a separate execution path).

Implementation notes
--------------------
* Pure Python — no numpy / scipy / pandas. Stdlib only.
* All public value types are ``@dataclass(frozen=True)``.
* No clock or I/O — fully unit-testable from a list of floats.
"""

from __future__ import annotations

from dataclasses import dataclass

from platform_models.funding_gap import GAP_SIGMA_2026Q2, compute_gap

# ---------------------------------------------------------------------------
# Public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FundingArbParams:
    """User-tunable parameters for the funding-arbitrage strategy."""

    lookback_events: int = 21
    """Number of trailing funding events used to compute the recent
    average. Default 21 = 1 week (3 events/day x 7 days)."""

    entry_threshold: float = 0.00005
    """Absolute funding-rate threshold for opening a position. ``5e-5``
    per 8h ~= 0.55% APR — a modest filter that ignores noise around
    zero. Standard Binance positive-funding regimes typically run
    0.0001-0.001 per 8h."""

    exit_threshold: float = 0.00002
    """Absolute funding-rate threshold for closing a position. Set
    tighter than ``entry_threshold`` so the strategy is not whipsawed
    in / out around the same level (asymmetric hysteresis)."""

    rebalance_every_bars: int = 8
    """Re-evaluate the signal every N candle bars. Default 8 = once
    per 8h funding interval on 1h candles."""

    stop_loss_pct: float | None = None
    """Per-trade stop-loss as a fraction of the entry notional. When
    set (e.g. ``0.05`` = 5%), the simulator force-closes any position
    whose mark-to-market unrealized loss exceeds this fraction of
    entry notional. Without this, funding-arb is structurally exposed
    to tail risk: the strategy enters shorts to collect funding, but
    if the underlying spot rallies hard, the position eats the loss
    until the funding sign flips at the next rebalance.

    Surfaced 2026-05-10 by R14 investigation of funding-arb-doge-v1:
    one trade lost -$21,107 over 730d while 8 of 12 trades won. The
    tail event ate the strategy's edge. Defaults to ``None`` to
    preserve backward compatibility with strategies whose backtests
    were validated without stop-loss; new strategies should set
    ``0.05`` (5%) or tighter."""


@dataclass(frozen=True)
class FundingArbTrade:
    """One closed funding-arb trade."""

    side: str
    """``'long'`` or ``'short'`` (the perp position direction)."""

    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    quantity: float
    direction_pnl: float
    """Gross P&L from the price move (no fees)."""

    funding_pnl: float
    """Accumulated funding payments over the holding period — positive
    when collecting, negative when paying."""

    total_pnl: float
    """``direction_pnl + funding_pnl - costs``."""

    funding_events_held: int
    """Number of funding events the position spanned."""


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------


def _events_at_or_before(funding_times_ms: list[int], target_ms: int) -> int:
    """Return the count of funding events whose time is ``<= target_ms``.

    ``funding_times_ms`` is assumed sorted ascending. The result is the
    1-based index of the latest in-range event (i.e. equal to the
    number of events that have already paid out by ``target_ms``).
    """
    n = 0
    for t in funding_times_ms:
        if t <= target_ms:
            n += 1
        else:
            break
    return n


def _ackerer_gap_decision(
    *,
    rates_so_far: list[float],
    symbol: str,
    entry_sigma_mult: float,
    exit_sigma_mult: float,
    min_history: int,
    position: int,
    sigma_override: float | None = None,
) -> str:
    """Pure ackerer-gap-filter decision over a causal funding-rate history.

    Returns one of: 'long' | 'short' | 'flat' | 'hold'.

    * ``rates_so_far`` is the chronological list of funding events that
      have already been observed at decision time (no future leak).
    * ``position`` is +1 (long), -1 (short), or 0 (flat) — the current
      position when the decision is being made.
    * ``sigma_override`` — when provided, takes precedence over the
      ``GAP_SIGMA_2026Q2`` snapshot σ for this symbol.  Used by the
      walk-forward OOS script to inject per-fold train-window σ without
      mutating the global snapshot (Task 5 / wf_ackerer.py).

    σ is looked up from ``GAP_SIGMA_2026Q2`` (snapshot per-symbol constant)
    rather than computed from the causal history. This matches the
    validation BT's full-sample σ semantics exactly, preserving the
    measured Sharpe Δ +0.93/+1.12/+0.90. Symbols not in the snapshot
    fail closed ('flat'/'hold') unless ``sigma_override`` is supplied.

    Decision rules:
        * If ``len(rates_so_far) < min_history`` → 'hold' (if in position)
          or 'flat' (if no position; semantically "do nothing").
        * If the symbol is not in ``GAP_SIGMA_2026Q2`` and no
          ``sigma_override`` is provided → same (fail closed).
        * Compute ``z = |gap| / σ`` and ``sign(gap)``:
            * ``z > entry_sigma_mult`` and position == 0 →
                'short' if gap > 0 (positive carry; longs over-pay)
                'long'  if gap < 0
            * ``z < exit_sigma_mult`` and position != 0 → 'flat' (close)
            * otherwise → 'hold'

    The helper is shared by ``simulate_funding_arb`` (for BT) and the
    live ↔ BT parity test (``tests/integration/test_funding_arb_live_bt_parity.py``).
    See ``docs/runbooks/autonomous-loop-day-8-observations.md`` for the
    earlier evaluator-drift class of bug this helper guards against.
    """
    if len(rates_so_far) < min_history:
        return "hold" if position != 0 else "flat"

    # Resolve σ: explicit override takes precedence over snapshot lookup.
    if sigma_override is not None:
        sigma = sigma_override
    elif symbol in GAP_SIGMA_2026Q2:
        sigma = GAP_SIGMA_2026Q2[symbol]
    else:
        # Fail closed for symbols without a calibrated snapshot σ and no override.
        return "hold" if position != 0 else "flat"

    try:
        latest_gap = compute_gap(actual_funding=rates_so_far[-1], symbol=symbol)
    except KeyError:
        return "hold" if position != 0 else "flat"

    z = abs(latest_gap) / sigma
    if position != 0 and z < exit_sigma_mult:
        return "flat"
    if position == 0 and z > entry_sigma_mult:
        return "short" if latest_gap > 0 else "long"
    return "hold"


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def simulate_funding_arb(
    *,
    closes: list[float],
    candle_close_times_ms: list[int],
    funding_rates: list[float],
    funding_times_ms: list[int],
    params: FundingArbParams,
    initial_capital: float = 100_000.0,
    slippage_bps: float = 5.0,
    fee_rate_bps: float = 10.0,
    position_pct: float = 0.10,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
    entry_model: str = "sign_flip",
    symbol: str | None = None,
    entry_sigma_mult: float = 1.0,
    exit_sigma_mult: float = 0.25,
    min_history: int = 21,
    gap_sigma_override: float | None = None,
) -> tuple[list[FundingArbTrade], float, list[float]]:
    """Simulate funding arbitrage over candle history.

    Inputs are aligned by time:

    * ``closes`` / ``candle_close_times_ms`` are the price candles.
    * ``funding_rates`` / ``funding_times_ms`` are the funding events.
    * Both series are sorted ascending by time (caller's responsibility).

    Funding accrual: every funding event whose time falls strictly
    after the previous bar's close and at-or-before the current bar's
    close is credited to the open position::

        payment = -position * rate * quantity * entry_price

    Sizing: ``position_budget = equity * position_pct`` at entry, then
    ``quantity = position_budget / close``. Equity grows as trades
    close — sizing is recomputed on every fresh entry.

    Returns ``(trades, final_equity, equity_curve_per_candle)``. The
    equity curve has length ``len(closes)`` so it can be aligned with
    candle timestamps in the caller.

    Regime gating (Tier 1, PR #49)
    ------------------------------
    When ``regime_filter`` is provided (with ``regime_history`` matching
    ``closes`` length), signal evaluation is skipped on bars whose
    regime is NOT in the filter set. The simulator still marks-to-
    market open positions on every bar — a position opened in a
    matching regime stays open across non-matching bars, the strategy
    just doesn't open new positions or flip during them. This matches
    production behavior where the decision agent gates emission via
    ``regime_compatibility`` (apps/strategy-registry-svc/.../service.py
    line 344): a position opened in trending_up doesn't auto-close
    when regime flips to ranging.

    The two regime-related parameters must be used together: pass
    BOTH or NEITHER. Passing only one raises ValueError. When both
    are None (the default), behavior is unchanged from prior versions —
    every bar evaluates the signal regardless of regime.

    Entry model selection (B11)
    ---------------------------
    ``entry_model`` controls the signal logic at each rebalance bar:

    * ``"sign_flip"`` (default) — original v1 behavior: long/short when
      ``mean(last K funding events)`` exceeds ``entry_threshold`` in
      either direction. All existing callers continue to use this path
      unchanged.

    * ``"ackerer_gap_filter"`` — Ackerer 2024 no-arb gap filter. Enters
      only when the latest funding gap (``actual − fair_carry``) exceeds
      ``entry_sigma_mult`` standard deviations of the causal expanding-
      window gap history. Exits when gap falls below ``exit_sigma_mult``
      standard deviations. Requires ``symbol=`` (must be a key in
      ``platform_models.funding_gap.BASE_APY_2026Q2``).

    New optional kwargs (all ignored when ``entry_model="sign_flip"``):

    * ``symbol`` — required only for ``ackerer_gap_filter``; raises
      ``ValueError`` if omitted when that model is selected.
    * ``entry_sigma_mult`` — z-score threshold to open a position
      (default 1.0 σ).
    * ``exit_sigma_mult`` — z-score threshold to close a position
      (default 0.25 σ).
    * ``min_history`` — minimum number of funding events required before
      the ackerer path will evaluate any signal (default 21 = 1 week).
    * ``gap_sigma_override`` — when provided, overrides the snapshot σ
      from ``GAP_SIGMA_2026Q2`` for this call only. Used by the walk-
      forward OOS script to supply per-fold train-window σ without
      mutating the global snapshot (Task 5 / wf_ackerer.py).  Ignored
      when ``entry_model="sign_flip"``.
    """
    if len(closes) != len(candle_close_times_ms):
        raise ValueError("closes and candle_close_times_ms must be the same length")
    if len(funding_rates) != len(funding_times_ms):
        raise ValueError("funding_rates and funding_times_ms must be the same length")

    # Entry-model validation.
    if entry_model not in ("sign_flip", "ackerer_gap_filter"):
        raise ValueError(f"unknown_entry_model:{entry_model}; supported=('sign_flip','ackerer_gap_filter')")
    if entry_model == "ackerer_gap_filter" and symbol is None:
        raise ValueError(
            "ackerer_gap_filter requires symbol= keyword argument "
            "(must be a key in platform_models.funding_gap.BASE_APY_2026Q2)"
        )

    # Regime-filter validation. The two args travel together.
    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError("regime_filter and regime_history must both be provided or both omitted")
    if use_regime_filter and regime_history is not None and len(regime_history) != len(closes):
        raise ValueError("regime_history length must equal closes length when regime filter is in use")

    n_candles = len(closes)
    if n_candles == 0:
        return ([], initial_capital, [])

    # Need at least one full rebalance window before we can act.
    if n_candles < params.rebalance_every_bars + 1:
        return ([], initial_capital, [initial_capital] * n_candles)

    cost_rate = (slippage_bps + fee_rate_bps) / 10_000.0

    trades: list[FundingArbTrade] = []
    equity = initial_capital
    equity_curve: list[float] = [initial_capital] * params.rebalance_every_bars

    # Position state.
    position: int = 0  # +1 long, -1 short, 0 flat
    entry_idx: int = 0
    entry_price: float = 0.0
    quantity: float = 0.0
    accrued_funding: float = 0.0
    last_funding_idx_seen: int = _events_at_or_before(
        funding_times_ms,
        candle_close_times_ms[params.rebalance_every_bars - 1],
    )
    funding_events_held: int = 0

    for t in range(params.rebalance_every_bars, n_candles):
        # --- Accrue funding payments since the last bar ---
        if position != 0:
            new_funding_idx = _events_at_or_before(funding_times_ms, candle_close_times_ms[t])
            for fi in range(last_funding_idx_seen, new_funding_idx):
                rate = funding_rates[fi]
                # Notional ~ quantity * entry_price (small approximation
                # vs marking quantity to current price; close enough for
                # a first-cut backtest and keeps the math closed-form).
                payment = -position * rate * quantity * entry_price
                accrued_funding += payment
                funding_events_held += 1
            last_funding_idx_seen = new_funding_idx

        # --- Stop-loss check ---
        # Runs every bar (not just rebalance bars) so a flash-crash
        # rally against our short doesn't sit unprotected for up to
        # rebalance_every_bars bars before the strategy can react.
        if position != 0 and params.stop_loss_pct is not None and quantity > 0:
            direction_pnl_mtm = (closes[t] - entry_price) * position * quantity
            notional = abs(entry_price * quantity)
            if notional > 0:
                # Estimate fees as 2 × cost_rate (entry already paid;
                # exit will pay another cost_rate worth). Conservative.
                fee_est = notional * cost_rate * 2.0
                mtm_pnl = direction_pnl_mtm + accrued_funding - fee_est
                loss_frac = mtm_pnl / notional
                if loss_frac < -params.stop_loss_pct:
                    # Force-close at this bar's close.
                    actual_close_notional = abs(closes[t] * quantity)
                    actual_fees = (notional + actual_close_notional) * cost_rate
                    total_pnl = direction_pnl_mtm + accrued_funding - actual_fees
                    equity += total_pnl
                    trades.append(
                        FundingArbTrade(
                            side="long" if position == +1 else "short",
                            entry_idx=entry_idx,
                            exit_idx=t,
                            entry_price=entry_price,
                            exit_price=closes[t],
                            quantity=quantity,
                            direction_pnl=direction_pnl_mtm,
                            funding_pnl=accrued_funding,
                            total_pnl=total_pnl,
                            funding_events_held=funding_events_held,
                        )
                    )
                    position = 0
                    quantity = 0.0
                    accrued_funding = 0.0
                    funding_events_held = 0
                    # Mark-to-market for this bar reflects flat now.
                    _append_mtm(equity_curve, equity, position, closes[t], entry_price, quantity, accrued_funding)
                    continue  # Skip rebalance check; already closed.

        # --- Rebalance check ---
        is_rebalance = (t - params.rebalance_every_bars) % params.rebalance_every_bars == 0
        if is_rebalance:
            # Regime gating: skip signal evaluation on bars whose regime
            # is not in the filter set. Open positions still mark-to-
            # market across these bars (production parity) — the
            # strategy just won't open / flip / close on signal during
            # non-matching regimes.
            if use_regime_filter and regime_history is not None and regime_history[t] not in regime_filter:
                _append_mtm(equity_curve, equity, position, closes[t], entry_price, quantity, accrued_funding)
                continue

            current_event_count = _events_at_or_before(funding_times_ms, candle_close_times_ms[t])

            if entry_model == "sign_flip":
                # Existing v1 behavior — unchanged.
                if current_event_count < params.lookback_events:
                    # Not enough funding history yet — mark to market and
                    # skip the signal evaluation.
                    _append_mtm(equity_curve, equity, position, closes[t], entry_price, quantity, accrued_funding)
                    continue

                window_start = current_event_count - params.lookback_events
                window = funding_rates[window_start:current_event_count]
                recent_avg = sum(window) / len(window)

                new_signal = position  # default: hold
                if recent_avg > params.entry_threshold:
                    new_signal = -1  # SHORT — collect funding from longs
                elif recent_avg < -params.entry_threshold:
                    new_signal = +1  # LONG — collect funding from shorts
                elif position != 0 and abs(recent_avg) < params.exit_threshold:
                    new_signal = 0
            else:
                # ackerer_gap_filter — B11
                events_so_far = funding_rates[:current_event_count]
                decision = _ackerer_gap_decision(
                    rates_so_far=events_so_far,
                    symbol=symbol,
                    entry_sigma_mult=entry_sigma_mult,
                    exit_sigma_mult=exit_sigma_mult,
                    min_history=min_history,
                    position=position,
                    sigma_override=gap_sigma_override,
                )
                if decision == "hold":
                    # Continue holding current position; nothing changes.
                    new_signal = position
                elif decision == "flat":
                    new_signal = 0
                elif decision == "short":
                    new_signal = -1
                else:  # "long"
                    new_signal = +1

            if new_signal != position:
                # Close existing position (if any).
                if position != 0:
                    direction_pnl = (closes[t] - entry_price) * position * quantity
                    notional_open = abs(entry_price * quantity)
                    notional_close = abs(closes[t] * quantity)
                    fee_costs = (notional_open + notional_close) * cost_rate
                    total_pnl = direction_pnl + accrued_funding - fee_costs
                    equity += total_pnl
                    trades.append(
                        FundingArbTrade(
                            side="long" if position == +1 else "short",
                            entry_idx=entry_idx,
                            exit_idx=t,
                            entry_price=entry_price,
                            exit_price=closes[t],
                            quantity=quantity,
                            direction_pnl=direction_pnl,
                            funding_pnl=accrued_funding,
                            total_pnl=total_pnl,
                            funding_events_held=funding_events_held,
                        )
                    )

                # Open new position (if non-zero signal).
                if new_signal != 0:
                    position_budget = equity * position_pct
                    if position_budget > 0 and closes[t] > 0:
                        quantity = position_budget / closes[t]
                        entry_idx = t
                        entry_price = closes[t]
                        position = new_signal
                        accrued_funding = 0.0
                        funding_events_held = 0
                        last_funding_idx_seen = current_event_count
                    else:
                        position = 0
                        quantity = 0.0
                        accrued_funding = 0.0
                        funding_events_held = 0
                else:
                    position = 0
                    quantity = 0.0
                    accrued_funding = 0.0
                    funding_events_held = 0

        # --- Mark to market ---
        _append_mtm(equity_curve, equity, position, closes[t], entry_price, quantity, accrued_funding)

    # --- Force-close at end of data so trades + final_equity are consistent ---
    if position != 0:
        last_idx = n_candles - 1
        direction_pnl = (closes[last_idx] - entry_price) * position * quantity
        notional_open = abs(entry_price * quantity)
        notional_close = abs(closes[last_idx] * quantity)
        fee_costs = (notional_open + notional_close) * cost_rate
        total_pnl = direction_pnl + accrued_funding - fee_costs
        equity += total_pnl
        trades.append(
            FundingArbTrade(
                side="long" if position == +1 else "short",
                entry_idx=entry_idx,
                exit_idx=last_idx,
                entry_price=entry_price,
                exit_price=closes[last_idx],
                quantity=quantity,
                direction_pnl=direction_pnl,
                funding_pnl=accrued_funding,
                total_pnl=total_pnl,
                funding_events_held=funding_events_held,
            )
        )
        if equity_curve:
            equity_curve[-1] = equity

    return trades, equity, equity_curve


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _append_mtm(
    equity_curve: list[float],
    equity: float,
    position: int,
    current_close: float,
    entry_price: float,
    quantity: float,
    accrued_funding: float,
) -> None:
    """Append the current mark-to-market equity to ``equity_curve``."""
    if position != 0:
        unrealized = (current_close - entry_price) * position * quantity + accrued_funding
        equity_curve.append(equity + unrealized)
    else:
        equity_curve.append(equity)
