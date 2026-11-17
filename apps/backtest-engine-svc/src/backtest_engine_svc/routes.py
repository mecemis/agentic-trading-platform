"""API routes for the Backtest Engine Service."""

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

from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
    run_parameter_sweep,
    run_walk_forward,
)

# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class BacktestRequest(BaseModel):
    """Request to run a backtest."""

    model_config = {"frozen": True}

    strategy_family: str = Field(..., description="Key into evaluator registry")
    strategy_params: dict[str, Any] = Field(default_factory=dict)
    symbol: str = Field(..., min_length=1)
    candles: list[dict[str, Any]] = Field(
        ...,
        min_length=10,
        description="OHLCV candle dicts with timestamp/open/high/low/close/volume",
    )
    initial_capital: float = Field(default=100_000.0, gt=0)
    slippage_bps: float = Field(default=5.0, ge=0)
    fee_rate_bps: float = Field(default=10.0, ge=0)
    max_open_positions: int = Field(default=1, ge=1)
    partner_candles: list[dict[str, Any]] | None = Field(
        default=None,
        description=(
            "Second-leg candles for dual-symbol strategies. For "
            "'pairs_trading' this is the x series; for 'perp_spot_basis' "
            "this is the SPOT leg candles. Required iff strategy_family "
            "in {'pairs_trading', 'perp_spot_basis'}; ignored for "
            "single-symbol families."
        ),
    )
    funding_rates: list[dict[str, Any]] | None = Field(
        default=None,
        description=(
            "Funding rate events for funding-rate-aware families "
            "(funding_arb, liquidation_cascade). Each dict must carry "
            "'funding_time' (ISO 8601) and 'funding_rate' (numeric). "
            "Required iff strategy_family in {'funding_arb', "
            "'liquidation_cascade'}; ignored for other families."
        ),
    )
    # Tier 1 regime gating (PR #53). Same shape as the matching fields
    # on WalkForwardRequest. When both fields are set, the runner only
    # evaluates strategy signals on bars whose regime is in the filter
    # set. ``regime_history`` must be index-parallel to ``candles``
    # (length-equal). ``regime_filter`` is a list (not a set) for JSON
    # friendliness; the handler converts to ``frozenset`` before
    # passing to the runner.
    regime_history: list[str] | None = Field(default=None)
    regime_filter: list[str] | None = Field(default=None)


class WalkForwardRequest(BaseModel):
    """Request to run walk-forward validation."""

    model_config = {"frozen": True}

    strategy_family: str
    strategy_params: dict[str, Any] = Field(default_factory=dict)
    symbol: str
    candles: list[dict[str, Any]] = Field(..., min_length=50)
    initial_capital: float = Field(default=100_000.0, gt=0)
    slippage_bps: float = Field(default=5.0, ge=0)
    fee_rate_bps: float = Field(default=10.0, ge=0)
    n_windows: int = Field(default=5, ge=2, le=20)
    train_pct: float = Field(default=0.70, gt=0.5, lt=0.95)
    # Same shape as ``BacktestRequest.partner_candles`` /
    # ``BacktestRequest.funding_rates``. Required iff the strategy family
    # is ``pairs_trading`` (partner_candles) or in
    # {``funding_arb``, ``liquidation_cascade``} (funding_rates); ignored
    # otherwise. The runner slices these per-window:
    # partner_candles by index (parallel-aligned to ``candles``),
    # funding_rates by ``funding_time`` falling in the window's candle
    # timestamp range.
    partner_candles: list[dict[str, Any]] | None = Field(default=None)
    funding_rates: list[dict[str, Any]] | None = Field(default=None)
    # Tier 1 regime gating (PR #51). When both fields are set, the
    # simulator only evaluates signals on bars whose regime is in the
    # filter set. ``regime_history`` must be index-parallel to ``candles``
    # (length-equal). The runner slices it per window like
    # ``partner_candles``. ``regime_filter`` is a list (not a set) for
    # JSON friendliness; the runner converts to ``frozenset`` before
    # passing to the simulator.
    regime_history: list[str] | None = Field(default=None)
    regime_filter: list[str] | None = Field(default=None)


class ParameterSweepRequest(BaseModel):
    """Request to run a parameter sweep."""

    model_config = {"frozen": True}

    strategy_family: str
    strategy_params: dict[str, Any] = Field(default_factory=dict)
    symbol: str
    candles: list[dict[str, Any]] = Field(..., min_length=10)
    initial_capital: float = Field(default=100_000.0, gt=0)
    slippage_bps: float = Field(default=5.0, ge=0)
    fee_rate_bps: float = Field(default=10.0, ge=0)
    sweep_param: str = Field(..., min_length=1)
    sweep_values: list[Any] = Field(..., min_length=2)
    optimization_metric: str = Field(default="sharpe_ratio")


class BacktestSummaryResponse(BaseModel):
    """Summary response for a backtest run."""

    run_id: str
    strategy_family: str
    symbol: str
    total_trades: int
    net_pnl: float
    sharpe_ratio: float | None
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float | None
    final_equity: float
    is_degraded: bool
    drift_flags: list[str]
    # Equity at each candle close (single-run path only). Optional /
    # nullable for backwards compatibility — legacy callers and the
    # walk-forward / parameter-sweep paths leave this as None. Used by
    # the learning-agent persister to derive PSR/DSR from period
    # returns (López de Prado §14.7.2 / §14.7.3) without requiring the
    # raw trade list.
    equity_curve: list[float] | None = None
    # Per-trade gross PnL series (single-run path only). Same series the
    # engine's evaluator uses to build the synthetic equity curve from
    # which the stored ``sharpe_ratio`` is derived. The persister uses
    # this to recompute PSR/DSR on the SAME period frequency as the
    # cohort Sharpes (otherwise DSR collapses because bar-level T=~8k
    # mismatches trade-level T=~150). Optional / nullable for
    # backwards-compat.
    trade_pnls: list[float] | None = None


class WalkForwardSummaryResponse(BaseModel):
    """Summary response for walk-forward validation."""

    run_id: str
    n_windows: int
    consistency_score: float
    avg_test_sharpe: float | None
    avg_test_pnl: float


class SweepSummaryResponse(BaseModel):
    """Summary response for parameter sweep."""

    run_id: str
    sweep_param: str
    n_points: int
    best_params: dict[str, Any]
    best_metric_value: float


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------


def build_router(*, jwt_settings: JWTSettings, auth_required: bool = True) -> APIRouter:
    """Build the backtest router with PROPOSE_STRATEGY guard.

    Backtests are analyst-tier operations: they do not move money, but
    they consume real compute and feed the promotion pipeline. A random
    unauthenticated caller must not be able to burn the engine or seed
    the lineage graph with unvetted runs.
    """
    router = APIRouter(prefix="/api/v1/backtest", tags=["backtest"])

    if auth_required:
        guard = Depends(require_scopes(Permission.PROPOSE_STRATEGY, settings=jwt_settings))
    else:

        async def _noop() -> None:
            return None

        guard = Depends(_noop)

    @router.post("/run", response_model=BacktestSummaryResponse)
    async def run_backtest_endpoint(
        request: BacktestRequest,
        _principal: AuthenticatedPrincipal | None = guard,
    ) -> BacktestSummaryResponse:
        """Run a single backtest and return summary metrics."""
        candles = _parse_candles(request.candles)
        config = BacktestConfig(
            strategy_family=request.strategy_family,
            strategy_params=request.strategy_params,
            symbol=request.symbol,
            initial_capital=request.initial_capital,
            slippage_bps=request.slippage_bps,
            fee_rate_bps=request.fee_rate_bps,
            max_open_positions=request.max_open_positions,
        )

        partner: list[Candle] | None = None
        if request.strategy_family == "pairs_trading":
            if request.partner_candles is None:
                raise HTTPException(
                    status_code=400,
                    detail="pairs_trading requires partner_candles",
                )
            if not request.strategy_params.get("partner_symbol"):
                raise HTTPException(
                    status_code=400,
                    detail="pairs_trading requires strategy_params.partner_symbol",
                )
            partner = _parse_candles(request.partner_candles)

        if request.strategy_family == "perp_spot_basis":
            if request.partner_candles is None:
                raise HTTPException(
                    status_code=400,
                    detail="perp_spot_basis requires partner_candles (the spot leg)",
                )
            partner = _parse_candles(request.partner_candles)

        funding: list[dict[str, Any]] | None = None
        if request.strategy_family in ("funding_arb", "liquidation_cascade"):
            if request.funding_rates is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"{request.strategy_family} requires funding_rates",
                )
            funding = request.funding_rates

        # Tier 1 regime gating: same travel-together + length validation
        # as the walk-forward endpoint. The 400-class check runs here so
        # the operator gets a clean error message rather than a 500
        # propagated from the runner.
        if (request.regime_filter is None) != (request.regime_history is None):
            raise HTTPException(
                status_code=400,
                detail="regime_filter and regime_history must both be provided or both omitted",
            )
        if request.regime_history is not None and len(request.regime_history) != len(candles):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"regime_history length ({len(request.regime_history)}) must match candles length ({len(candles)})"
                ),
            )
        regime_filter_set: frozenset[str] | None = (
            frozenset(request.regime_filter) if request.regime_filter is not None else None
        )

        try:
            result = run_backtest(
                candles,
                config,
                partner_candles=partner,
                funding_rates=funding,
                regime_history=request.regime_history,
                regime_filter=regime_filter_set,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        # Flatten the (timestamp, equity) tuples into a list of equity
        # values — the persister only needs the equity series to derive
        # period returns for PSR/DSR. Timestamps stay internal to the
        # engine.
        equity_values = [eq for _ts, eq in result.equity_curve]

        # Per-trade gross PnLs: same series the engine's evaluator uses
        # to compute the stored ``sharpe_ratio`` (via
        # ``_synthetic_equity_curve(pnls, initial_capital)`` →
        # ``_to_period_returns`` → ``compute_sharpe_ratio``). Forwarding
        # this lets the persister recompute PSR/DSR on the SAME return
        # frequency as the cohort Sharpes — otherwise the bar-level
        # equity has T ~= 8k while the cohort SRs are at trade-level
        # T ~= 150, so the variance terms disagree and DSR collapses.
        trade_pnls_list: list[float] = [t.pnl for t in result.trades]

        return BacktestSummaryResponse(
            run_id=result.run_id,
            strategy_family=config.strategy_family,
            symbol=config.symbol,
            total_trades=result.evaluation.total_trades,
            net_pnl=result.evaluation.net_pnl,
            sharpe_ratio=result.evaluation.sharpe_ratio,
            max_drawdown_pct=result.evaluation.max_drawdown_pct,
            win_rate=result.evaluation.win_rate,
            profit_factor=result.evaluation.profit_factor,
            final_equity=result.final_equity,
            is_degraded=result.evaluation.is_degraded,
            drift_flags=result.evaluation.drift_flags,
            equity_curve=equity_values,
            trade_pnls=trade_pnls_list,
        )

    @router.post("/walk-forward", response_model=WalkForwardSummaryResponse)
    async def run_walk_forward_endpoint(
        request: WalkForwardRequest,
        _principal: AuthenticatedPrincipal | None = guard,
    ) -> WalkForwardSummaryResponse:
        """Run walk-forward validation and return consistency metrics."""
        candles = _parse_candles(request.candles)
        config = BacktestConfig(
            strategy_family=request.strategy_family,
            strategy_params=request.strategy_params,
            symbol=request.symbol,
            initial_capital=request.initial_capital,
            slippage_bps=request.slippage_bps,
            fee_rate_bps=request.fee_rate_bps,
        )

        # Mirror the per-family validation from the single-run endpoint
        # so the WF endpoint surfaces the same 400-class errors before
        # entering the runner. The runner re-validates as a safety net.
        partner: list[Candle] | None = None
        if request.strategy_family == "pairs_trading":
            if request.partner_candles is None:
                raise HTTPException(
                    status_code=400,
                    detail="pairs_trading walk-forward requires partner_candles",
                )
            if not request.strategy_params.get("partner_symbol"):
                raise HTTPException(
                    status_code=400,
                    detail="pairs_trading requires strategy_params.partner_symbol",
                )
            partner = _parse_candles(request.partner_candles)

        if request.strategy_family == "perp_spot_basis":
            if request.partner_candles is None:
                raise HTTPException(
                    status_code=400,
                    detail="perp_spot_basis walk-forward requires partner_candles (the spot leg)",
                )
            partner = _parse_candles(request.partner_candles)

        funding: list[dict[str, Any]] | None = None
        if request.strategy_family in ("funding_arb", "liquidation_cascade"):
            if request.funding_rates is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"{request.strategy_family} walk-forward requires funding_rates",
                )
            funding = request.funding_rates

        # Tier 1 regime gating: the two fields must travel together,
        # and ``regime_history`` length must match ``candles`` length.
        # The 400-class validation runs here so the operator gets a
        # clean error message rather than a 500 from the runner.
        if (request.regime_filter is None) != (request.regime_history is None):
            raise HTTPException(
                status_code=400,
                detail="regime_filter and regime_history must both be provided or both omitted",
            )
        if request.regime_history is not None and len(request.regime_history) != len(candles):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"regime_history length ({len(request.regime_history)}) must match candles length ({len(candles)})"
                ),
            )
        regime_filter_set: frozenset[str] | None = (
            frozenset(request.regime_filter) if request.regime_filter is not None else None
        )

        try:
            result = run_walk_forward(
                candles,
                config,
                n_windows=request.n_windows,
                train_pct=request.train_pct,
                partner_candles=partner,
                funding_rates=funding,
                regime_history=request.regime_history,
                regime_filter=regime_filter_set,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        return WalkForwardSummaryResponse(
            run_id=result.run_id,
            n_windows=len(result.windows),
            consistency_score=result.consistency_score,
            avg_test_sharpe=result.avg_test_sharpe,
            avg_test_pnl=result.avg_test_pnl,
        )

    @router.post("/parameter-sweep", response_model=SweepSummaryResponse)
    async def run_sweep_endpoint(
        request: ParameterSweepRequest,
        _principal: AuthenticatedPrincipal | None = guard,
    ) -> SweepSummaryResponse:
        """Run a parameter sweep and return best configuration."""
        candles = _parse_candles(request.candles)
        config = BacktestConfig(
            strategy_family=request.strategy_family,
            strategy_params=request.strategy_params,
            symbol=request.symbol,
            initial_capital=request.initial_capital,
            slippage_bps=request.slippage_bps,
            fee_rate_bps=request.fee_rate_bps,
        )

        try:
            result = run_parameter_sweep(
                candles,
                config,
                sweep_param=request.sweep_param,
                sweep_values=request.sweep_values,
                optimization_metric=request.optimization_metric,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        return SweepSummaryResponse(
            run_id=result.run_id,
            sweep_param=result.sweep_param,
            n_points=len(result.results),
            best_params=result.best_params,
            best_metric_value=result.best_metric_value,
        )

    return router


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_candles(raw: list[dict[str, Any]]) -> list[Candle]:
    """Parse raw candle dicts into Candle dataclasses."""
    candles = []
    for c in raw:
        try:
            candles.append(
                Candle(
                    timestamp=str(c["timestamp"]),
                    open=float(c["open"]),
                    high=float(c["high"]),
                    low=float(c["low"]),
                    close=float(c["close"]),
                    volume=float(c.get("volume", 0)),
                )
            )
        except (KeyError, ValueError, TypeError) as e:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid candle data: {e}",
            ) from e
    return candles
