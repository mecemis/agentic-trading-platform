"""API endpoints for the Risk Engine Service.

The /evaluate endpoint is THE critical path — it must respond within
the configured timeout (500ms dev, 200ms prod). All other endpoints
are operational controls for managing risk state.

FAIL-CLOSED: If any error occurs during evaluation, the response is REJECT.

Auth policy:
  - ``/evaluate`` stays UNAUTHENTICATED. It is an internal
    service-to-service call on the private network. Adding JWT
    verification would add latency to the 200ms budget with no
    security benefit (callers are other platform services, not
    end users). This decision is explicit and auditable.
  - All operational endpoints (kill-switch, multiplier, symbol
    disable, maintenance, daily reset) require RBAC scopes.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, cast

from fastapi import APIRouter, Depends, Request, status
from platform_reliability import RetryPolicy, retry_async
from platform_security import (
    AuthenticatedPrincipal,
    JWTSettings,
    Permission,
    require_scopes,
)
from pydantic import BaseModel, Field

from platform_config import get_clock, get_nats
from platform_events.envelope import EventEnvelope
from platform_events.subjects import Subjects
from platform_observability import get_logger
from platform_observability.metrics import risk_check_duration
from platform_risk.contracts import RiskCheckResult, RiskRequest, RiskResponse
from risk_engine_svc.checks import (
    check_max_concurrent_positions,
    check_max_daily_loss,
    check_max_drawdown,
)
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.engine import RiskEngine, effective_config
from risk_engine_svc.state import RiskStateManager

logger = get_logger(__name__)

_AUDIT_RETRY = RetryPolicy(
    max_attempts=3,
    initial_delay=0.02,
    max_delay=0.2,
    backoff_factor=2.0,
    jitter=0.2,
)

# Configured thresholds GET /limits reports, as set (before the multiplier scales them).
_REPORTED_PARAMETERS = (
    "max_position_pct",
    "max_notional",
    "max_daily_loss_pct",
    "max_drawdown_pct",
    "max_concurrent_positions",
    "max_gross_exposure_pct",
    "max_net_exposure_pct",
    "stale_data_threshold_s",
    "max_per_symbol_leverage_default",
    "max_portfolio_aggregate_leverage",
)


async def _broadcast_kill_switch(
    *,
    engaged: bool,
    environment: str,
    reason: str,
    actor: str,
) -> None:
    """Publish a push kill-switch event on NATS.

    Execution services subscribe to ``gov.kill_switch.engaged`` /
    ``gov.kill_switch.released`` and halt order submission within a
    single event delivery. This is the LOW-LATENCY path; the 5-second
    polling loop is retained as a redundant safety net in case the
    subscription drops.

    Publish failures are logged but do NOT block the HTTP response —
    the authoritative state has already been written in Postgres/Redis
    and the poll loop will catch up.
    """
    subject = Subjects.KILL_SWITCH_ENGAGED.format() if engaged else Subjects.KILL_SWITCH_RELEASED.format()
    envelope = EventEnvelope.create(
        event_type=("gov.kill_switch.engaged" if engaged else "gov.kill_switch.released"),
        source="risk-engine-svc",
        environment=environment,  # type: ignore[arg-type]
        payload={
            "engaged": engaged,
            "environment": environment,
            "reason": reason,
            "actor": actor,
            "emitted_at": get_clock().now().isoformat(),
        },
    )
    try:
        nats_bus = get_nats()
        await nats_bus.publish_event(subject, envelope)
        logger.info(
            "kill_switch_push_broadcast",
            subject=subject,
            engaged=engaged,
            environment=environment,
        )
    except Exception:  # noqa: BLE001 — best-effort, never block the HTTP caller
        logger.exception(
            "kill_switch_push_failed",
            subject=subject,
            environment=environment,
        )


def _acting_actor(principal: AuthenticatedPrincipal | None, claimed: str | None, *, fallback: str) -> str:
    """Who an operational change is attributed to.

    The token proves which caller made the request; the body may name the operator
    that caller acts for (the api-gateway acts for the dashboard operator). Both are
    recorded so neither the human nor the authenticated service is lost.
    """
    name = (claimed or "").strip()
    if principal is None:
        return name or fallback
    if name and name != principal.subject:
        return f"{name} via {principal.subject}"
    return principal.subject


# ---------------------------------------------------------------------------
# Request/response models for operational endpoints
# ---------------------------------------------------------------------------


class KillSwitchRequest(BaseModel):
    """Request to activate the kill switch."""

    reason: str
    activated_by: str
    environment: str = "paper"


class MaintenanceModeRequest(BaseModel):
    """Request to toggle maintenance mode."""

    active: bool
    environment: str = "paper"


class RiskMultiplierRequest(BaseModel):
    """Request to set the global risk multiplier."""

    multiplier: float = Field(gt=0.0, le=10.0)
    environment: str = "paper"


class SymbolRequest(BaseModel):
    """Request to disable or enable a symbol."""

    symbol: str
    environment: str = "paper"


class ResetBookRequest(BaseModel):
    """Request to reset the risk book after a paper account reset."""

    environment: str = "paper"
    equity: float = Field(gt=0.0, description="The reset account's equity, the new peak")


class ResetDailyRequest(BaseModel):
    """Request to reset daily counters."""

    environment: str = "paper"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_engine(request: Request) -> RiskEngine:
    return cast("RiskEngine", request.app.state.risk_engine)


def _get_state_manager(request: Request) -> RiskStateManager:
    return cast("RiskStateManager", request.app.state.state_manager)


def _get_risk_settings(request: Request) -> RiskEngineSettings:
    return cast("RiskEngineSettings", request.app.state.risk_settings)


async def _publish_audit_with_retry(
    subject: str,
    envelope: EventEnvelope,
    trace_id: str,
) -> None:
    """Publish risk audit event to NATS with bounded retry."""
    bus = get_nats()

    async def _do() -> None:
        await bus.publish_event(subject, envelope)

    def _on_retry(attempt: int, err: BaseException) -> None:
        logger.warning(
            "risk_audit_retry",
            attempt=attempt,
            error=str(err),
            trace_id=trace_id,
        )

    try:
        await retry_async(_do, policy=_AUDIT_RETRY, on_retry=_on_retry)
    except Exception as exc:
        # Audit must NEVER fail the critical path
        logger.error(
            "risk_audit_failed",
            error=str(exc),
            trace_id=trace_id,
        )


def _publish_audit_event(
    request: RiskRequest,
    response: RiskResponse,
    settings_nats_subject: str,
) -> None:
    """Build and fire audit publish (non-blocking)."""
    try:
        envelope = EventEnvelope.create(
            event_type="risk.evaluation.completed",
            source="risk-engine-svc",
            environment=request.environment,
            payload={
                "symbol": request.symbol,
                "direction": request.direction,
                "strategy_id": request.strategy_id,
                "notional_value": str(request.notional_value),
                "verdict": response.verdict,
                "checks_passed": [c.model_dump() for c in response.checks_passed],
                "checks_failed": [c.model_dump() for c in response.checks_failed],
                "utilization": response.utilization,
            },
            trace_id=request.trace_id,
        )
        asyncio.create_task(
            _publish_audit_with_retry(
                settings_nats_subject,
                envelope,
                request.trace_id,
            )
        )
    except Exception as exc:
        logger.warning(
            "audit_event_build_failed",
            error=str(exc),
            trace_id=request.trace_id,
        )


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------


def build_router(
    *,
    jwt_settings: JWTSettings,
    auth_required: bool = True,
    app: Any,
) -> APIRouter:
    """Build the risk engine router with RBAC-bound operational endpoints.

    Scope map:
        * /evaluate          — NO AUTH (internal service-to-service hot path)
        * /state             — READ_STRATEGIES
        * /limits            — READ_STRATEGIES
        * /kill-switch       — ACTIVATE_KILL_SWITCH
        * /maintenance       — OVERRIDE_RISK
        * /multiplier        — OVERRIDE_RISK
        * /disable-symbol    — OVERRIDE_RISK
        * /reset-daily       — OVERRIDE_RISK
        * /state/reset       — OVERRIDE_RISK
    """
    router = APIRouter(prefix="/api/v1/risk", tags=["risk"])

    def _scope(perm: Permission) -> Any:
        if not auth_required:

            async def _noop() -> None:
                return None

            return Depends(_noop)
        return Depends(require_scopes(perm, settings=jwt_settings))

    read_guard = _scope(Permission.READ_STRATEGIES)
    kill_switch_guard = _scope(Permission.ACTIVATE_KILL_SWITCH)
    override_guard = _scope(Permission.OVERRIDE_RISK)

    # -----------------------------------------------------------------
    # THE critical endpoint — NO AUTH
    # -----------------------------------------------------------------

    @router.post(
        "/evaluate",
        response_model=RiskResponse,
        summary="Evaluate a trade intent against risk limits",
        description=(
            "Synchronous risk gate. Every trade intent MUST pass through this "
            "endpoint before execution. Fail-closed: timeouts and errors result "
            "in REJECT. UNAUTHENTICATED by design — internal service-to-service "
            "call on the private network."
        ),
    )
    async def evaluate_risk(
        risk_request: RiskRequest,
        http_request: Request,
    ) -> RiskResponse:
        engine = _get_engine(http_request)
        state_mgr = _get_state_manager(http_request)
        rsettings = _get_risk_settings(http_request)
        start = time.monotonic()

        try:
            timeout_s = rsettings.timeout_ms / 1000.0

            async def _do_evaluate() -> RiskResponse:
                state = await state_mgr.get_state(risk_request.environment)
                return await engine.evaluate(risk_request, state)

            response = await asyncio.wait_for(_do_evaluate(), timeout=timeout_s)

        except TimeoutError:
            elapsed_ms = (time.monotonic() - start) * 1000
            logger.error(
                "risk_evaluation_timeout",
                timeout_ms=rsettings.timeout_ms,
                elapsed_ms=round(elapsed_ms, 2),
                trace_id=risk_request.trace_id,
                symbol=risk_request.symbol,
            )
            risk_check_duration.labels(check_type="timeout").observe(time.monotonic() - start)
            response = RiskResponse(
                verdict="rejected",
                checks_failed=[
                    RiskCheckResult(
                        check_name="timeout",
                        passed=False,
                        reason=f"Risk evaluation timed out after {rsettings.timeout_ms}ms",
                    )
                ],
            )

        except Exception as exc:
            elapsed_ms = (time.monotonic() - start) * 1000
            logger.error(
                "risk_evaluation_error",
                error=str(exc),
                elapsed_ms=round(elapsed_ms, 2),
                trace_id=risk_request.trace_id,
                symbol=risk_request.symbol,
            )
            response = RiskResponse(
                verdict="rejected",
                checks_failed=[
                    RiskCheckResult(
                        check_name="internal_error",
                        passed=False,
                        reason=f"Risk evaluation failed: {type(exc).__name__}",
                    )
                ],
            )

        _publish_audit_event(risk_request, response, rsettings.nats_audit_subject)
        return response

    # -----------------------------------------------------------------
    # State query
    # -----------------------------------------------------------------

    @router.get(
        "/state",
        summary="Get current risk state",
    )
    async def get_risk_state(
        http_request: Request,
        environment: str = "paper",
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        state_mgr = _get_state_manager(http_request)
        state = await state_mgr.get_state(environment)
        return {
            "environment": state.environment,
            "daily_pnl": float(state.daily_pnl),
            "daily_loss_count": state.daily_loss_count,
            "peak_equity": float(state.peak_equity),
            "current_drawdown_pct": float(state.current_drawdown_pct),
            "open_position_count": state.open_position_count,
            "gross_exposure": float(state.gross_exposure),
            "net_exposure": float(state.net_exposure),
            "kill_switch_active": state.kill_switch_active,
            "kill_switch_reason": state.kill_switch_reason,
            "kill_switch_activated_at": (
                state.kill_switch_activated_at.isoformat() if state.kill_switch_activated_at else None
            ),
            "maintenance_mode": state.maintenance_mode,
            "global_risk_multiplier": state.global_risk_multiplier,
            "disabled_symbols": state.disabled_symbols or [],
            "updated_at": (state.updated_at.isoformat() if state.updated_at else None),
        }

    @router.get(
        "/limits",
        summary="Thresholds the gate applies now",
        description=(
            "Runs the state-level checks (daily loss, drawdown, open positions) "
            "with the effective settings, operator multiplier included, so the "
            "reported thresholds are exactly the ones the gate enforces."
        ),
    )
    async def get_risk_limits(
        http_request: Request,
        environment: str = "paper",
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> dict[str, Any]:
        state = await _get_state_manager(http_request).get_state(environment)
        config = effective_config(_get_risk_settings(http_request), state)
        checks = [
            check_max_daily_loss(state, config),
            check_max_drawdown(state, config),
            check_max_concurrent_positions(state, config),
        ]
        return {
            "environment": environment,
            "global_risk_multiplier": config.global_risk_multiplier,
            "checks": [c.model_dump(mode="json") for c in checks],
            "parameters": {name: getattr(config, name) for name in _REPORTED_PARAMETERS},
        }

    # -----------------------------------------------------------------
    # Kill switch
    # -----------------------------------------------------------------

    @router.post(
        "/kill-switch",
        status_code=status.HTTP_200_OK,
        summary="Activate kill switch",
    )
    async def activate_kill_switch(
        body: KillSwitchRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = kill_switch_guard,
    ) -> dict[str, str]:
        state_mgr = _get_state_manager(http_request)
        actor = _acting_actor(principal, body.activated_by, fallback="unknown")
        logger.info(
            "risk_kill_switch_audit",
            actor=actor,
            action="activate",
            environment=body.environment,
            reason=body.reason,
        )
        await state_mgr.activate_kill_switch(
            environment=body.environment,
            reason=body.reason,
            activated_by=actor,
        )
        # Push-based propagation. In addition to the 5-second poll,
        # execution services subscribe to gov.kill_switch.engaged so
        # they stop submitting orders within one event delivery.
        await _broadcast_kill_switch(
            engaged=True,
            environment=body.environment,
            reason=body.reason,
            actor=actor,
        )
        return {
            "status": "activated",
            "environment": body.environment,
            "reason": body.reason,
        }

    @router.delete(
        "/kill-switch",
        status_code=status.HTTP_200_OK,
        summary="Deactivate kill switch",
    )
    async def deactivate_kill_switch(
        http_request: Request,
        environment: str = "paper",
        released_by: str | None = None,
        principal: AuthenticatedPrincipal | None = kill_switch_guard,
    ) -> dict[str, str]:
        state_mgr = _get_state_manager(http_request)
        actor = _acting_actor(principal, released_by, fallback="system")
        logger.info(
            "risk_kill_switch_audit",
            actor=actor,
            action="deactivate",
            environment=environment,
        )
        await state_mgr.deactivate_kill_switch(environment)
        await _broadcast_kill_switch(
            engaged=False,
            environment=environment,
            reason="",
            actor=actor,
        )
        return {"status": "deactivated", "environment": environment}

    # -----------------------------------------------------------------
    # Maintenance mode
    # -----------------------------------------------------------------

    @router.post(
        "/maintenance",
        status_code=status.HTTP_200_OK,
        summary="Toggle maintenance mode",
    )
    async def toggle_maintenance_mode(
        body: MaintenanceModeRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, Any]:
        state_mgr = _get_state_manager(http_request)
        actor = principal.subject if principal else "system"
        logger.info(
            "risk_maintenance_audit",
            actor=actor,
            active=body.active,
            environment=body.environment,
        )
        await state_mgr.set_maintenance_mode(body.environment, body.active)
        return {
            "status": "enabled" if body.active else "disabled",
            "environment": body.environment,
        }

    # -----------------------------------------------------------------
    # Risk multiplier
    # -----------------------------------------------------------------

    @router.put(
        "/multiplier",
        status_code=status.HTTP_200_OK,
        summary="Set global risk multiplier",
    )
    async def set_risk_multiplier(
        body: RiskMultiplierRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, Any]:
        state_mgr = _get_state_manager(http_request)
        actor = principal.subject if principal else "system"
        logger.info(
            "risk_multiplier_audit",
            actor=actor,
            multiplier=body.multiplier,
            environment=body.environment,
        )
        await state_mgr.set_global_risk_multiplier(body.environment, body.multiplier)
        return {
            "multiplier": body.multiplier,
            "environment": body.environment,
        }

    # -----------------------------------------------------------------
    # Symbol disable/enable
    # -----------------------------------------------------------------

    @router.post(
        "/disable-symbol",
        status_code=status.HTTP_200_OK,
        summary="Disable a symbol",
    )
    async def disable_symbol(
        body: SymbolRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, str]:
        state_mgr = _get_state_manager(http_request)
        actor = principal.subject if principal else "system"
        logger.info(
            "risk_symbol_disable_audit",
            actor=actor,
            symbol=body.symbol,
            environment=body.environment,
        )
        await state_mgr.disable_symbol(body.environment, body.symbol)
        return {
            "status": "disabled",
            "symbol": body.symbol,
            "environment": body.environment,
        }

    @router.delete(
        "/disable-symbol",
        status_code=status.HTTP_200_OK,
        summary="Re-enable a symbol",
    )
    async def enable_symbol(
        body: SymbolRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, str]:
        state_mgr = _get_state_manager(http_request)
        actor = principal.subject if principal else "system"
        logger.info(
            "risk_symbol_enable_audit",
            actor=actor,
            symbol=body.symbol,
            environment=body.environment,
        )
        await state_mgr.enable_symbol(body.environment, body.symbol)
        return {
            "status": "enabled",
            "symbol": body.symbol,
            "environment": body.environment,
        }

    # -----------------------------------------------------------------
    # Daily reset
    # -----------------------------------------------------------------

    @router.post(
        "/reset-daily",
        status_code=status.HTTP_200_OK,
        summary="Reset daily counters",
    )
    async def reset_daily_counters(
        body: ResetDailyRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, str]:
        state_mgr = _get_state_manager(http_request)
        actor = principal.subject if principal else "system"
        logger.info(
            "risk_daily_reset_audit",
            actor=actor,
            environment=body.environment,
        )
        await state_mgr.reset_daily_counters(body.environment)
        return {"status": "reset", "environment": body.environment}

    @router.post(
        "/state/reset",
        status_code=status.HTTP_200_OK,
        summary="Reset the risk book after a paper account reset (stops are kept)",
    )
    async def reset_book(
        body: ResetBookRequest,
        http_request: Request,
        principal: AuthenticatedPrincipal | None = override_guard,
    ) -> dict[str, Any]:
        state_mgr = _get_state_manager(http_request)
        actor = principal.subject if principal else "system"
        logger.info("risk_book_reset_audit", actor=actor, environment=body.environment, equity=body.equity)
        await state_mgr.reset_book(body.environment, body.equity)
        return {"status": "reset", "environment": body.environment, "peak_equity": body.equity}

    return router
