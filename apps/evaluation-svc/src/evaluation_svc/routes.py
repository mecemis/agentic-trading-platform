"""API routes for the Evaluation Service."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from platform_security import (
    AuthenticatedPrincipal,
    JWTSettings,
    Permission,
    require_scopes,
)
from pydantic import BaseModel, Field

from evaluation_svc.metrics import (
    TradeRecord,
    check_promotion_gates,
    evaluate_trades,
)

# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class EvaluateTradesRequest(BaseModel):
    """Request to evaluate a set of trades."""

    model_config = {"frozen": True}

    trades: list[dict[str, Any]] = Field(..., min_length=1)
    initial_capital: float = Field(default=100_000.0, gt=0)
    risk_free_rate: float = Field(default=0.0)
    rolling_window: int = Field(default=30, ge=5)
    # Cohort SRs (period-frequency) for DSR computation. When omitted
    # or empty, DSR remains None and the gate fails closed.
    sr_trials_in_cohort: list[float] | None = Field(default=None)


class EvaluationResponse(BaseModel):
    """Full evaluation report response."""

    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    total_pnl: float
    total_fees: float
    net_pnl: float
    sharpe_ratio: float | None
    sortino_ratio: float | None
    calmar_ratio: float | None
    max_drawdown_pct: float
    max_drawdown_duration_hours: float | None
    profit_factor: float | None
    expectancy: float | None
    avg_win: float | None
    avg_loss: float | None
    avg_slippage_bps: float | None
    total_slippage_cost: float | None
    return_on_capital: float | None
    rolling_sharpe_std: float | None
    is_degraded: bool
    degradation_reason: str | None
    drift_flags: list[str]
    psr: float | None = None
    dsr: float | None = None


class GateCheckRequest(BaseModel):
    """Request to check promotion gates."""

    model_config = {"frozen": True}

    trades: list[dict[str, Any]] = Field(..., min_length=1)
    target_stage: str = Field(..., min_length=1)
    initial_capital: float = Field(default=100_000.0, gt=0)


class GateCheckResponse(BaseModel):
    """Promotion gate check results."""

    all_passed: bool
    target_stage: str
    gates: list[dict[str, Any]]
    blocking: list[str]


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------


def build_router(*, jwt_settings: JWTSettings, auth_required: bool = True) -> APIRouter:
    """Build the evaluation router with auth dependencies wired in.

    Read endpoints require the ``READ_STRATEGIES`` permission so that
    only authenticated analysts and operators can run evaluations.
    When ``auth_required`` is False (e.g. local dev), the router is
    returned unguarded — useful for ``curl`` probes but never for prod.
    """
    router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])

    if auth_required:
        guard = Depends(require_scopes(Permission.READ_STRATEGIES, settings=jwt_settings))
    else:

        async def _noop() -> None:
            return None

        guard = Depends(_noop)

    @router.post("/evaluate", response_model=EvaluationResponse)
    async def evaluate_trades_endpoint(
        request: EvaluateTradesRequest,
        _principal: AuthenticatedPrincipal | None = guard,
    ) -> EvaluationResponse:
        """Evaluate a set of trades and return the full evaluation report."""
        trades = _parse_trades(request.trades)

        report = evaluate_trades(
            trades=trades,
            initial_capital=request.initial_capital,
            risk_free_rate=request.risk_free_rate,
            rolling_window=request.rolling_window,
            sr_trials_in_cohort=request.sr_trials_in_cohort,
        )

        return EvaluationResponse(
            total_trades=report.total_trades,
            winning_trades=report.winning_trades,
            losing_trades=report.losing_trades,
            win_rate=report.win_rate,
            total_pnl=report.total_pnl,
            total_fees=report.total_fees,
            net_pnl=report.net_pnl,
            sharpe_ratio=report.sharpe_ratio,
            sortino_ratio=report.sortino_ratio,
            calmar_ratio=report.calmar_ratio,
            max_drawdown_pct=report.max_drawdown_pct,
            max_drawdown_duration_hours=report.max_drawdown_duration_hours,
            profit_factor=report.profit_factor,
            expectancy=report.expectancy,
            avg_win=report.avg_win,
            avg_loss=report.avg_loss,
            avg_slippage_bps=report.avg_slippage_bps,
            total_slippage_cost=report.total_slippage_cost,
            return_on_capital=report.return_on_capital,
            rolling_sharpe_std=report.rolling_sharpe_std,
            is_degraded=report.is_degraded,
            degradation_reason=report.degradation_reason,
            drift_flags=report.drift_flags,
            psr=report.psr,
            dsr=report.dsr,
        )

    @router.post("/check-gates", response_model=GateCheckResponse)
    async def check_gates_endpoint(
        request: GateCheckRequest,
        _principal: AuthenticatedPrincipal | None = guard,
    ) -> GateCheckResponse:
        """Check promotion gate criteria against a set of trades."""
        trades = _parse_trades(request.trades)

        report = evaluate_trades(
            trades=trades,
            initial_capital=request.initial_capital,
        )

        gates = check_promotion_gates(report, request.target_stage)
        blocking = [g.gate_name for g in gates if not g.passed]

        return GateCheckResponse(
            all_passed=len(blocking) == 0,
            target_stage=request.target_stage,
            gates=[
                {
                    "gate_name": g.gate_name,
                    "passed": g.passed,
                    "criteria": g.criteria,
                    "actual": g.actual,
                    "reason": g.reason,
                }
                for g in gates
            ],
            blocking=blocking,
        )

    return router


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_trades(raw: list[dict[str, Any]]) -> list[TradeRecord]:
    """Parse raw trade dicts into TradeRecord dataclasses."""
    trades = []
    for t in raw:
        try:
            trades.append(
                TradeRecord(
                    symbol=str(t.get("symbol", "")),
                    direction=str(t["direction"]),
                    entry_price=float(t["entry_price"]),
                    exit_price=float(t["exit_price"]),
                    quantity=float(t["quantity"]),
                    pnl=float(t["pnl"]),
                    fee=float(t.get("fee", 0)),
                    slippage_bps=float(t.get("slippage_bps", 0)),
                    entry_at=str(t.get("entry_at", "")),
                    exit_at=str(t.get("exit_at", "")),
                    exit_reason=str(t.get("exit_reason", "unknown")),
                )
            )
        except (KeyError, ValueError, TypeError) as e:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid trade data: {e}",
            ) from e
    return trades
