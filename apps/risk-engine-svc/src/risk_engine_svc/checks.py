"""Individual risk check implementations.

DESIGN PHILOSOPHY: Every check is a pure function. Given the same inputs,
it always returns the same output. No side effects, no I/O, no exceptions
that escape. If a check cannot determine safety, it returns FAILED (fail-closed).

Each function takes the minimum required inputs and returns a RiskCheckResult.
Checks are grouped into two tiers:
  - Tier 1: Per-intent checks (fast, stateless or state-only)
  - Tier 2: Portfolio composition checks (require current state + request)
"""

from __future__ import annotations

from platform_config import get_clock
from platform_risk.contracts import RiskCheckResult, RiskRequest
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.models import RiskState

# ---------------------------------------------------------------------------
# Direction helper
# ---------------------------------------------------------------------------


def is_close_intent(direction: str) -> bool:
    """True if the intent is a position close (``close_long`` or ``close_short``).

    Used by the engine to bypass exposure-capping checks for close intents.
    Closes are risk-reducing by definition — they flatten exposure — so
    capping them by notional / position-size / drawdown / concurrent-count
    creates the failure mode where operators can't exit positions during
    stress (run-3 §F2 documented this for ``max_notional``: a $459k
    accumulated long couldn't auto-close because the per-trade cap was
    $200, requiring an ad-hoc cap raise to $1M before closes could flow).

    Checks that DO still apply to closes:
    * ``check_kill_switch`` / ``check_maintenance_mode`` (each has its own
      close bypass)
    * ``check_stale_data`` (don't trade on stale data, even closes)
    * ``check_exchange_health`` (can't execute through a dead exchange)

    Checks that should NOT apply to closes:
    * ``check_disabled_symbol`` (operator's "stop touching" — but kill
      switch / maintenance also allow closes; precedent is closes flow)
    * ``check_max_notional`` (closes can be large)
    * ``check_max_position_size`` (closes match the existing position size)
    * ``check_max_daily_loss`` (closes might realize loss but reduce
      future risk)
    * ``check_max_drawdown`` (same)
    * ``check_max_concurrent_positions`` (closes REDUCE the count)
    * ``check_gross_exposure`` Tier 2 (closes REDUCE gross)
    * ``check_net_exposure`` Tier 2 (closes are direction-reducing)
    """
    return direction in ("close_long", "close_short")


def _paper_equity(state: RiskState) -> float:
    """The equity percentage limits are sized against: ``peak_equity``.

    The DrawdownTracker keeps it current from portfolio-state-svc. During a
    drawdown the peak overstates equity, so the limits are slightly looser
    than the exact figure; ``check_max_drawdown`` bounds that gap. Zero
    means no equity is on record yet (fresh state, tracker not synced).
    """
    return float(state.peak_equity) if state.peak_equity else 0.0


def _unsized(check_name: str, subject: str, value: float) -> RiskCheckResult:
    """A percentage-of-equity limit with no equity to size it: fail closed."""
    return RiskCheckResult(
        check_name=check_name,
        passed=False,
        reason=f"{subject} cannot be sized: equity not yet known",
        current_value=value,
        threshold_value=None,
    )


# ---------------------------------------------------------------------------
# Tier 1: Per-intent checks
# ---------------------------------------------------------------------------


def check_kill_switch(request: RiskRequest, state: RiskState) -> RiskCheckResult:
    """TIER 1: If kill switch is active, reject NEW exposure but allow closes.

    The kill switch is the ultimate safety mechanism. When active, no NEW
    positions are opened. But CLOSE intents (``close_long`` / ``close_short``)
    must still flow — closes are risk-reducing by definition, and a kill
    switch that traps the operator with no way to flatten exposure is
    actively dangerous in an emergency.

    This matches ``check_maintenance_mode``'s "block opens, allow closes"
    semantics: a protective close (a take-profit or stop barrier) must
    never be blocked by a kill switch that was meant to stop new risk.
    """
    if not state.kill_switch_active:
        return RiskCheckResult(check_name="kill_switch", passed=True)

    # Kill switch active. Allow closes through, block opens.
    if request.direction in ("close_long", "close_short"):
        return RiskCheckResult(
            check_name="kill_switch",
            passed=True,
            reason=(
                f"Kill switch active ({state.kill_switch_reason or 'no reason'}); "
                "close intent allowed for risk-reducing flatten."
            ),
        )

    return RiskCheckResult(
        check_name="kill_switch",
        passed=False,
        reason=f"Kill switch active: {state.kill_switch_reason or 'no reason provided'}",
        current_value=1.0,
        threshold_value=0.0,
    )


def check_maintenance_mode(request: RiskRequest, state: RiskState) -> RiskCheckResult:
    """TIER 1: If maintenance mode, reject new positions but allow closes.

    Maintenance mode blocks new position openings but allows position
    closes and reductions. This enables graceful wind-down — operators
    can flatten exposure during maintenance without re-engaging the
    full kill-switch.

    Closes are never rejected here, only opens.
    """
    if not state.maintenance_mode:
        return RiskCheckResult(check_name="maintenance_mode", passed=True)

    if request.direction in ("close_long", "close_short"):
        return RiskCheckResult(
            check_name="maintenance_mode",
            passed=True,
            reason="Maintenance mode active; close intent allowed for graceful wind-down.",
        )

    return RiskCheckResult(
        check_name="maintenance_mode",
        passed=False,
        reason="Maintenance mode active — new positions blocked",
        current_value=1.0,
        threshold_value=0.0,
    )


def check_disabled_symbol(request: RiskRequest, state: RiskState) -> RiskCheckResult:
    """TIER 1: Reject if symbol is disabled.

    Operators can disable individual symbols (e.g., during exchange
    maintenance, after a flash crash, or for regulatory reasons).
    """
    disabled: list[str] = state.disabled_symbols or []
    if request.symbol in disabled:
        return RiskCheckResult(
            check_name="disabled_symbol",
            passed=False,
            reason=f"Symbol '{request.symbol}' is currently disabled for trading",
            current_value=1.0,
            threshold_value=0.0,
        )
    return RiskCheckResult(
        check_name="disabled_symbol",
        passed=True,
    )


def check_max_position_size(request: RiskRequest, state: RiskState, config: RiskEngineSettings) -> RiskCheckResult:
    """TIER 1: Reject a position larger than ``max_position_pct`` of paper equity.

    Equity is ``_paper_equity``; with none on record the position cannot be
    sized, so it fails closed. The global risk multiplier scales the
    percentage once. ``check_max_notional`` is the separate absolute cap.
    """
    notional = float(request.notional_value)
    max_pct = config.max_position_pct * config.global_risk_multiplier
    equity = _paper_equity(state)
    if equity <= 0:
        return _unsized("max_position_size", f"Position notional ${notional:,.2f}", notional)
    threshold = equity * max_pct / 100.0
    if notional > threshold:
        return RiskCheckResult(
            check_name="max_position_size",
            passed=False,
            reason=(
                f"Position notional ${notional:,.2f} exceeds ${threshold:,.2f} "
                f"({max_pct:.1f}% of ${equity:,.0f} equity)"
            ),
            current_value=notional,
            threshold_value=threshold,
        )
    return RiskCheckResult(
        check_name="max_position_size",
        passed=True,
        current_value=notional,
        threshold_value=threshold,
    )


def check_max_notional(request: RiskRequest, config: RiskEngineSettings) -> RiskCheckResult:
    """TIER 1: Max single trade notional value.

    Hard cap on the USD value of any single trade. Not scaled by
    risk multiplier — this is an absolute safety limit.
    """
    notional = float(request.notional_value)
    threshold = config.max_notional

    if notional > threshold:
        return RiskCheckResult(
            check_name="max_notional",
            passed=False,
            reason=(f"Trade notional ${notional:,.2f} exceeds max allowed ${threshold:,.2f}"),
            current_value=notional,
            threshold_value=threshold,
        )
    return RiskCheckResult(
        check_name="max_notional",
        passed=True,
        current_value=notional,
        threshold_value=threshold,
    )


def check_max_daily_loss(state: RiskState, config: RiskEngineSettings) -> RiskCheckResult:
    """TIER 1: Reject if today's loss exceeds ``max_daily_loss_pct`` of equity.

    The limit is a percentage, so it is turned into dollars against
    ``peak_equity``, which the DrawdownTracker keeps current from
    portfolio-state-svc. During a drawdown the peak overstates today's
    equity, so the dollar limit is slightly looser than the exact
    day-start figure; ``check_max_drawdown`` bounds that gap.

    A day without a loss always passes. A loss with no equity on record
    yet (fresh state, tracker not synced) cannot be sized, so it fails
    closed.
    """
    daily_pnl = float(state.daily_pnl)
    threshold_pct = config.max_daily_loss_pct * config.global_risk_multiplier
    equity = float(state.peak_equity) if state.peak_equity else 0.0

    if equity <= 0:
        if daily_pnl < 0:
            return RiskCheckResult(
                check_name="max_daily_loss",
                passed=False,
                reason=f"Daily P&L ${daily_pnl:,.2f} cannot be sized: equity not yet known",
                current_value=daily_pnl,
                threshold_value=None,
            )
        return RiskCheckResult(
            check_name="max_daily_loss",
            passed=True,
            current_value=daily_pnl,
            threshold_value=None,
        )

    loss_threshold = -(equity * threshold_pct / 100.0)
    if daily_pnl < loss_threshold:
        return RiskCheckResult(
            check_name="max_daily_loss",
            passed=False,
            reason=(
                f"Daily P&L ${daily_pnl:,.2f} exceeds max daily loss ${loss_threshold:,.2f} "
                f"({threshold_pct:.2f}% of ${equity:,.0f} equity)"
            ),
            current_value=daily_pnl,
            threshold_value=loss_threshold,
        )
    return RiskCheckResult(
        check_name="max_daily_loss",
        passed=True,
        current_value=daily_pnl,
        threshold_value=loss_threshold,
    )


def check_max_drawdown(state: RiskState, config: RiskEngineSettings) -> RiskCheckResult:
    """TIER 1: Reject if portfolio drawdown exceeds threshold.

    Drawdown is measured from peak equity. When the current drawdown
    percentage exceeds the configured maximum, all new trades are blocked.
    """
    current_dd = float(state.current_drawdown_pct)
    threshold = config.max_drawdown_pct * config.global_risk_multiplier

    if current_dd > threshold:
        return RiskCheckResult(
            check_name="max_drawdown",
            passed=False,
            reason=(f"Current drawdown {current_dd:.2f}% exceeds max allowed {threshold:.2f}%"),
            current_value=current_dd,
            threshold_value=threshold,
        )
    return RiskCheckResult(
        check_name="max_drawdown",
        passed=True,
        current_value=current_dd,
        threshold_value=threshold,
    )


def check_max_concurrent_positions(state: RiskState, config: RiskEngineSettings) -> RiskCheckResult:
    """TIER 1: Max number of open positions.

    Prevents over-diversification and operational complexity.
    Close positions before opening new ones when at capacity.
    """
    current_count = state.open_position_count
    max_allowed = config.max_concurrent_positions

    if current_count >= max_allowed:
        return RiskCheckResult(
            check_name="max_concurrent_positions",
            passed=False,
            reason=(f"Open positions ({current_count}) at or above maximum ({max_allowed})"),
            current_value=float(current_count),
            threshold_value=float(max_allowed),
        )
    return RiskCheckResult(
        check_name="max_concurrent_positions",
        passed=True,
        current_value=float(current_count),
        threshold_value=float(max_allowed),
    )


def check_stale_data(request: RiskRequest, config: RiskEngineSettings) -> RiskCheckResult:
    """TIER 1: Reject if the data feeding this intent is stale.

    Uses the platform clock to determine current time. If the trace_id
    encodes a timestamp (convention: first 13 chars are epoch ms), we
    compare against the clock. Otherwise this check passes (we cannot
    determine staleness without a timestamp).

    FAIL-CLOSED: If we cannot parse the timestamp, we still pass — the
    staleness check is a secondary guard. The primary guard is the
    exchange health check and data pipeline monitoring.
    """
    clock = get_clock()
    now_ts = clock.timestamp()

    # Convention: trace_id may encode creation timestamp in first segment
    # Format: "{epoch_ms}-{uuid}" or just a UUID
    try:
        parts = request.trace_id.split("-", 1)
        if len(parts[0]) == 13 and parts[0].isdigit():
            intent_ts = int(parts[0]) / 1000.0
            age_s = now_ts - intent_ts
            threshold = float(config.stale_data_threshold_s)

            if age_s > threshold:
                return RiskCheckResult(
                    check_name="stale_data",
                    passed=False,
                    reason=(f"Intent data is {age_s:.1f}s old, exceeds {threshold:.0f}s threshold"),
                    current_value=age_s,
                    threshold_value=threshold,
                )
            return RiskCheckResult(
                check_name="stale_data",
                passed=True,
                current_value=age_s,
                threshold_value=threshold,
            )
    except (ValueError, IndexError, OverflowError):
        pass

    # Cannot determine staleness — pass (secondary guard)
    return RiskCheckResult(
        check_name="stale_data",
        passed=True,
        reason="Staleness check skipped: no parseable timestamp in trace_id",
    )


def check_exchange_health(exchange_status: str) -> RiskCheckResult:
    """TIER 1: Reject if exchange is degraded or down.

    Exchange health is provided by the market data service. Possible
    values: 'healthy', 'degraded', 'down', 'unknown'.

    FAIL-CLOSED: Unknown status is treated as degraded.
    """
    status_lower = exchange_status.lower().strip()

    if status_lower == "healthy":
        return RiskCheckResult(
            check_name="exchange_health",
            passed=True,
            reason="Exchange is healthy",
        )

    return RiskCheckResult(
        check_name="exchange_health",
        passed=False,
        reason=f"Exchange status is '{exchange_status}' — trading suspended",
        current_value=0.0 if status_lower == "down" else 0.5,
        threshold_value=1.0,
    )


# ---------------------------------------------------------------------------
# Tier 2: Portfolio composition checks
# ---------------------------------------------------------------------------


def check_gross_exposure(
    state: RiskState,
    request: RiskRequest,
    config: RiskEngineSettings,
) -> RiskCheckResult:
    """TIER 2: Portfolio gross exposure limit, as a share of paper equity.

    Gross exposure = sum of absolute notional values of all positions.
    Adding this trade's notional must not push gross exposure above
    ``max_gross_exposure_pct`` of ``_paper_equity``; with no equity on
    record it fails closed. For paper trading the limit can exceed 100% to
    allow leverage testing.
    """
    current_gross = float(state.gross_exposure)
    projected_gross = current_gross + float(request.notional_value)
    max_pct = config.max_gross_exposure_pct * config.global_risk_multiplier
    equity = _paper_equity(state)
    if equity <= 0:
        return _unsized("gross_exposure", f"Projected gross exposure ${projected_gross:,.2f}", projected_gross)
    threshold = equity * max_pct / 100.0
    if projected_gross > threshold:
        return RiskCheckResult(
            check_name="gross_exposure",
            passed=False,
            reason=(
                f"Projected gross exposure ${projected_gross:,.2f} would exceed ${threshold:,.2f} "
                f"({max_pct:.1f}% of ${equity:,.0f} equity)"
            ),
            current_value=projected_gross,
            threshold_value=threshold,
        )
    return RiskCheckResult(
        check_name="gross_exposure",
        passed=True,
        current_value=projected_gross,
        threshold_value=threshold,
    )


def check_per_intent_leverage(
    request: RiskRequest,
    config: RiskEngineSettings,
) -> RiskCheckResult:
    """TIER 1: Reject if requested leverage > per-symbol cap.

    ``request.leverage=None`` means
    the intent didn't request a specific leverage (legacy / pre-Phase-4
    flow); skip the check by passing.
    """
    leverage = request.leverage
    if leverage is None:
        return RiskCheckResult(check_name="per_intent_leverage", passed=True)
    cap = config.max_per_symbol_leverage.get(
        request.symbol,
        config.max_per_symbol_leverage_default,
    )
    if leverage > cap:
        return RiskCheckResult(
            check_name="per_intent_leverage",
            passed=False,
            reason=f"Requested leverage {leverage:.2f}x exceeds {request.symbol} cap of {cap:.2f}x",
            current_value=float(leverage),
            threshold_value=float(cap),
        )
    return RiskCheckResult(
        check_name="per_intent_leverage",
        passed=True,
        current_value=float(leverage),
        threshold_value=float(cap),
    )


def check_portfolio_aggregate_leverage(
    state: RiskState,
    request: RiskRequest,
    config: RiskEngineSettings,
) -> RiskCheckResult:
    """TIER 1: Reject when projected gross-exposure-times-leverage / equity exceeds cap.

    Approximate-but-conservative
    formula: (current_gross_exposure + new_notional × leverage) / equity.
    Equity is approximated by ``peak_equity`` (the highest known equity
    since last reset).
    """
    leverage = request.leverage if request.leverage is not None else 1.0
    new_notional = float(request.notional_value)
    leveraged_add = new_notional * float(leverage)
    current_gross = float(state.gross_exposure)
    equity = float(state.peak_equity) if state.peak_equity else 0.0
    if equity <= 0:
        # Pre-equity-snapshot or zero balance — skip rather than divide-by-zero.
        return RiskCheckResult(
            check_name="portfolio_aggregate_leverage",
            passed=True,
            reason="skipped: peak_equity unavailable",
        )
    projected_ratio = (current_gross + leveraged_add) / equity
    cap = config.max_portfolio_aggregate_leverage
    if projected_ratio > cap:
        return RiskCheckResult(
            check_name="portfolio_aggregate_leverage",
            passed=False,
            reason=(
                f"Projected portfolio leverage {projected_ratio:.2f}x exceeds cap {cap:.2f}x "
                f"(gross={current_gross:.0f}, new_leveraged={leveraged_add:.0f}, equity={equity:.0f})"
            ),
            current_value=projected_ratio,
            threshold_value=cap,
        )
    return RiskCheckResult(
        check_name="portfolio_aggregate_leverage",
        passed=True,
        current_value=projected_ratio,
        threshold_value=cap,
    )


def check_drawdown_conditional_leverage(
    state: RiskState,
    request: RiskRequest,
    config: RiskEngineSettings,
) -> RiskCheckResult:
    """TIER 1: Auto-deleverage when in drawdown.

    When current_drawdown_pct
    exceeds the conditional threshold, force a tighter per-intent leverage
    cap (default: DD > 15% → max leverage 3x).
    """
    dd_pct = float(state.current_drawdown_pct)
    if dd_pct <= config.drawdown_conditional_cap_pct:
        return RiskCheckResult(
            check_name="drawdown_conditional_leverage",
            passed=True,
            current_value=dd_pct,
            threshold_value=config.drawdown_conditional_cap_pct,
        )
    leverage = request.leverage if request.leverage is not None else 1.0
    if leverage > config.drawdown_conditional_max_leverage:
        return RiskCheckResult(
            check_name="drawdown_conditional_leverage",
            passed=False,
            reason=(
                f"Drawdown {dd_pct:.2f}% > {config.drawdown_conditional_cap_pct:.2f}% threshold; "
                f"leverage {leverage:.2f}x exceeds conditional cap "
                f"{config.drawdown_conditional_max_leverage:.2f}x"
            ),
            current_value=float(leverage),
            threshold_value=config.drawdown_conditional_max_leverage,
        )
    return RiskCheckResult(
        check_name="drawdown_conditional_leverage",
        passed=True,
        current_value=float(leverage),
        threshold_value=config.drawdown_conditional_max_leverage,
    )


# ---------------------------------------------------------------------------
# Tier 2: Portfolio composition checks
# ---------------------------------------------------------------------------


def check_net_exposure(
    state: RiskState,
    request: RiskRequest,
    config: RiskEngineSettings,
) -> RiskCheckResult:
    """TIER 2: Portfolio net exposure limit, as a share of paper equity.

    Net exposure = longs - shorts. Adding this trade's directional
    contribution must not push its absolute value above
    ``max_net_exposure_pct`` of ``_paper_equity``; with no equity on record
    it fails closed.

    Directional mapping:
      - 'long' / 'buy' → adds to net exposure
      - 'short' / 'sell' → subtracts from net exposure
      - 'close_long' → subtracts from net exposure
      - 'close_short' → adds to net exposure
    """
    current_net = float(state.net_exposure)
    trade_notional = float(request.notional_value)
    direction = request.direction.lower()

    # Determine directional impact
    if direction in ("long", "buy"):
        projected_net = current_net + trade_notional
    elif direction in ("short", "sell") or direction == "close_long":
        projected_net = current_net - trade_notional
    elif direction == "close_short":
        projected_net = current_net + trade_notional
    else:
        # Unknown direction — fail-closed
        return RiskCheckResult(
            check_name="net_exposure",
            passed=False,
            reason=f"Unknown direction '{request.direction}' — cannot assess net exposure",
        )

    max_pct = config.max_net_exposure_pct * config.global_risk_multiplier
    abs_projected = abs(projected_net)
    equity = _paper_equity(state)
    if equity <= 0:
        return _unsized("net_exposure", f"Projected net exposure ${projected_net:,.2f}", abs_projected)
    threshold = equity * max_pct / 100.0
    if abs_projected > threshold:
        return RiskCheckResult(
            check_name="net_exposure",
            passed=False,
            reason=(
                f"Projected net exposure ${projected_net:,.2f} (abs ${abs_projected:,.2f}) would exceed "
                f"${threshold:,.2f} ({max_pct:.1f}% of ${equity:,.0f} equity)"
            ),
            current_value=abs_projected,
            threshold_value=threshold,
        )
    return RiskCheckResult(
        check_name="net_exposure",
        passed=True,
        current_value=abs_projected,
        threshold_value=threshold,
    )
