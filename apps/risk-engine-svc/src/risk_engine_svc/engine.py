"""Risk engine core — deterministic risk evaluation.

INVARIANT: If any check fails or any error occurs, the verdict is REJECT.
This is fail-closed by design. There is no "maybe" — only APPROVED or REJECTED.

The engine is stateless: it receives all required data as arguments and
produces a verdict. State management is handled by RiskStateManager.
Metrics and audit logging are handled by the caller (routes).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Literal

from platform_observability import get_logger
from platform_observability.metrics import (
    risk_check_duration,
    risk_rejection_total,
    risk_utilization_ratio,
)
from platform_risk.contracts import RiskCheckResult, RiskRequest, RiskResponse
from risk_engine_svc.checks import (
    check_disabled_symbol,
    check_drawdown_conditional_leverage,
    check_exchange_health,
    check_gross_exposure,
    check_kill_switch,
    check_maintenance_mode,
    check_max_concurrent_positions,
    check_max_daily_loss,
    check_max_drawdown,
    check_max_notional,
    check_max_position_size,
    check_net_exposure,
    check_per_intent_leverage,
    check_portfolio_aggregate_leverage,
    check_stale_data,
    is_close_intent,
)

if TYPE_CHECKING:
    from risk_engine_svc.config import RiskEngineSettings
    from risk_engine_svc.models import RiskState

logger = get_logger(__name__)


def effective_config(config: RiskEngineSettings, state: RiskState) -> RiskEngineSettings:
    """The settings the checks apply for this state.

    The operator's multiplier (``PUT /multiplier``, stored on the risk state)
    compounds with the static ``global_risk_multiplier`` setting, so a static
    tightening survives a neutral operator multiplier and vice versa. Returns
    a copy; the base settings are never mutated.
    """
    multiplier = config.global_risk_multiplier * float(state.global_risk_multiplier)
    return config.model_copy(update={"global_risk_multiplier": multiplier})


class RiskEngine:
    """Deterministic risk evaluation engine.

    INVARIANT: If any check fails or any error occurs, the verdict is REJECT.
    This is fail-closed by design.

    Usage:
        engine = RiskEngine(settings)
        response = await engine.evaluate(request, state)

    The engine runs checks in two tiers:
      - Tier 1: Per-intent checks (kill switch, limits, staleness, etc.)
      - Tier 2: Portfolio composition checks (exposure limits)

    If any Tier 1 check fails, Tier 2 is skipped entirely to save time
    and avoid misleading partial results.
    """

    __slots__ = ("_config",)

    def __init__(self, config: RiskEngineSettings) -> None:
        self._config = config

    async def evaluate(
        self,
        request: RiskRequest,
        state: RiskState,
        exchange_health: str = "healthy",
    ) -> RiskResponse:
        """Run all risk checks and return verdict.

        Tier 1 checks run first. If any Tier 1 fails, skip Tier 2.
        All checks are logged for audit trail completeness.

        This method NEVER raises exceptions to the caller. Any internal
        error is caught and converted to a REJECT verdict.

        Args:
            request: The trade intent to evaluate.
            state: Current risk state from RiskStateManager.
            exchange_health: Exchange health status string.

        Returns:
            RiskResponse with verdict, passed/failed checks, and utilization.
        """
        start = time.monotonic()
        checks_passed: list[RiskCheckResult] = []
        checks_failed: list[RiskCheckResult] = []

        try:
            # --- Tier 1: Per-intent checks ---
            config = effective_config(self._config, state)
            tier1_results = self._run_tier1(request, state, config, exchange_health)

            for result in tier1_results:
                if result.passed:
                    checks_passed.append(result)
                else:
                    checks_failed.append(result)

            # --- Tier 2: Portfolio composition (only if all Tier 1 passed) ---
            if not checks_failed:
                tier2_results = self._run_tier2(request, state, config)
                for result in tier2_results:
                    if result.passed:
                        checks_passed.append(result)
                    else:
                        checks_failed.append(result)

            # --- Determine verdict ---
            verdict: Literal["approved", "rejected"] = "approved" if not checks_failed else "rejected"

        except Exception as exc:
            # FAIL-CLOSED: Any unexpected error results in rejection
            logger.error(
                "risk_evaluation_error",
                error=str(exc),
                trace_id=request.trace_id,
                symbol=request.symbol,
            )
            checks_failed.append(
                RiskCheckResult(
                    check_name="internal_error",
                    passed=False,
                    reason=f"Internal error during risk evaluation: {type(exc).__name__}",
                )
            )
            verdict = "rejected"

        elapsed = time.monotonic() - start

        # --- Record metrics ---
        risk_check_duration.labels(check_type="full_evaluation").observe(elapsed)

        if verdict == "rejected":
            for failed in checks_failed:
                risk_rejection_total.labels(reason=failed.check_name).inc()

        # Update utilization gauges
        self._update_utilization_metrics(state)

        # Build utilization summary for response
        utilization = self._build_utilization(state)

        logger.info(
            "risk_evaluation_complete",
            verdict=verdict,
            checks_passed=len(checks_passed),
            checks_failed=len(checks_failed),
            elapsed_ms=round(elapsed * 1000, 2),
            trace_id=request.trace_id,
            symbol=request.symbol,
            direction=request.direction,
        )

        return RiskResponse(
            verdict=verdict,
            checks_passed=checks_passed,
            checks_failed=checks_failed,
            utilization=utilization,
        )

    def _run_tier1(
        self,
        request: RiskRequest,
        state: RiskState,
        config: RiskEngineSettings,
        exchange_health: str,
    ) -> list[RiskCheckResult]:
        """Execute all Tier 1 per-intent risk checks.

        Order matters: kill switch and maintenance are checked first
        because they are the cheapest and most authoritative.

        Close intents (``close_long`` / ``close_short``) bypass the
        exposure-capping checks because closes are risk-reducing by
        definition — gating them on caps creates the failure mode where
        operators can't exit positions during stress. See
        ``checks.is_close_intent`` docstring + run-3 runbook §F2 for
        the historical bandaid.
        """
        # Always-run checks: gate execution feasibility, not exposure
        # accumulation. These apply to closes too.
        results: list[RiskCheckResult] = [
            check_kill_switch(request, state),
            check_maintenance_mode(request, state),
            check_stale_data(request, config),
            check_exchange_health(exchange_health),
        ]
        if not is_close_intent(request.direction):
            # Open-only checks: cap exposure / position count / loss.
            results.extend(
                [
                    check_disabled_symbol(request, state),
                    check_max_notional(request, config),
                    check_max_position_size(request, state, config),
                    check_max_daily_loss(state, config),
                    check_max_drawdown(state, config),
                    check_max_concurrent_positions(state, config),
                    check_per_intent_leverage(request, config),
                    check_portfolio_aggregate_leverage(state, request, config),
                    check_drawdown_conditional_leverage(state, request, config),
                ]
            )
        return results

    def _run_tier2(
        self,
        request: RiskRequest,
        state: RiskState,
        config: RiskEngineSettings,
    ) -> list[RiskCheckResult]:
        """Execute all Tier 2 portfolio composition checks.

        Skipped entirely for close intents: closes REDUCE both gross and
        net exposure, so checks that gate on projected exposure are
        guaranteed false-positives for closes.
        """
        if is_close_intent(request.direction):
            return []
        return [
            check_gross_exposure(state, request, config),
            check_net_exposure(state, request, config),
        ]

    def _update_utilization_metrics(self, state: RiskState) -> None:
        """Push current utilization ratios to Prometheus gauges."""
        try:
            if self._config.max_concurrent_positions > 0:
                risk_utilization_ratio.labels(dimension="positions").set(
                    state.open_position_count / self._config.max_concurrent_positions
                )
            if self._config.max_drawdown_pct > 0:
                risk_utilization_ratio.labels(dimension="drawdown").set(
                    float(state.current_drawdown_pct) / self._config.max_drawdown_pct
                )
        except Exception:
            # Metrics should never break the critical path
            pass

    def _build_utilization(self, state: RiskState) -> dict[str, object]:
        """Build a utilization summary dict for the RiskResponse."""
        return {
            "open_positions": state.open_position_count,
            "max_positions": self._config.max_concurrent_positions,
            "daily_pnl": float(state.daily_pnl),
            "current_drawdown_pct": float(state.current_drawdown_pct),
            "gross_exposure": float(state.gross_exposure),
            "net_exposure": float(state.net_exposure),
            "kill_switch_active": state.kill_switch_active,
            "maintenance_mode": state.maintenance_mode,
        }
