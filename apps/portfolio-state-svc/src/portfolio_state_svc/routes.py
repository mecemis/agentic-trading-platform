"""API endpoints for the Portfolio State Service.

Provides synchronous HTTP access to portfolio state for other services
(notably position-sizing-agent and risk-engine-svc). All state reads
go through PortfolioStateService which owns the canonical data.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from platform_config import get_clock
from platform_observability import get_logger
from portfolio_state_svc.service import PortfolioStateService

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/portfolio", tags=["portfolio"])

# Set during app startup (see main.py)
_service: PortfolioStateService | None = None


def init_routes(service: PortfolioStateService) -> None:
    """Initialize route dependencies. Called once at startup."""
    global _service  # noqa: PLW0603
    _service = service


def _get_service() -> PortfolioStateService:
    if _service is None:
        raise RuntimeError("PortfolioStateService not initialized")
    return _service


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class BalanceResponse(BaseModel):
    """Current portfolio balance."""

    environment: str
    total_equity: float
    available_balance: float
    margin_used: float
    unrealized_pnl: float
    realized_pnl_today: float
    peak_equity: float
    updated_at: str


class EquityResponse(BaseModel):
    """Just the equity number -- lightweight for sizing service."""

    environment: str
    total_equity: str
    timestamp: str


class PositionResponse(BaseModel):
    """A single position."""

    id: str
    environment: str
    symbol: str
    strategy_id: str
    side: str
    quantity: float
    avg_entry_price: float
    current_price: float
    unrealized_pnl: float
    realized_pnl: float
    position_type: str
    opened_at: str | None
    updated_at: str


class ExposureResponse(BaseModel):
    """Exposure breakdown."""

    asset_exposures: list[dict[str, Any]]
    strategy_exposures: list[dict[str, Any]]
    gross_exposure: str
    net_exposure: str
    timestamp: str


class AllocationResponse(BaseModel):
    """Capital allocation state for a strategy."""

    environment: str
    strategy_id: str
    allocated_weight: float
    current_weight: float
    max_weight: float
    updated_at: str


class AllocationUpdateRequest(BaseModel):
    """Request to update allocation weight."""

    allocated_weight: float = Field(ge=0.0, le=1.0)
    max_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    environment: str = "paper"


class ResetRequest(BaseModel):
    """Request to reset portfolio state."""

    environment: str = "paper"


class ExchangePositionInput(BaseModel):
    """One exchange position in a reconcile-to-exchange snapshot."""

    symbol: str
    side: str
    quantity: float = Field(ge=0.0)
    avg_entry_price: float | None = None


class ReconcileToExchangeRequest(BaseModel):
    """Operator request to set internal state to a provided exchange snapshot."""

    environment: str
    total_equity: float = Field(ge=0.0)
    available_balance: float = Field(ge=0.0)
    positions: list[ExchangePositionInput] = Field(default_factory=list)
    reason: str = ""


class RefreshCheckpointsRequest(BaseModel):
    """Request to re-anchor position checkpoints to current canonical positions.

    Called by reconciliation-svc after a clean cycle (no position_drift). When
    ``symbols`` is empty, all symbols for the environment are refreshed.
    """

    environment: str
    symbols: list[str] = Field(default_factory=list)


class ReanchorTrailingRequest(BaseModel):
    """Request to repair ATR trailing stops whose stored ATR is too small.

    Moves live stop levels, so ``dry_run`` defaults to True: the caller has to
    ask twice. ``trail_distance_bps`` states are never touched — they are
    proportional by construction. Empty ``symbols`` covers the environment.
    """

    environment: str
    symbols: list[str] = Field(default_factory=list)
    #: ATR as a percentage of entry price. 2.5 is the documented
    #: strategy-decision-agent fallback the trail multipliers were tuned for.
    atr_pct_of_entry: Decimal = Field(default=Decimal("2.5"), gt=0, le=50)
    dry_run: bool = True


class ClearTrailingRequest(BaseModel):
    """Request to drop trailing_stop_state from open positions.

    For retiring a trailing exit from a family that already has positions open.
    ``barrier_state`` is left alone — the protective stop is a different exit.
    Empty ``strategy_ids`` covers the environment.
    """

    environment: str
    strategy_ids: list[str] = Field(default_factory=list)
    dry_run: bool = True


class SnapshotResponse(BaseModel):
    """A portfolio snapshot."""

    id: str
    environment: str
    total_equity: float
    available_balance: float
    unrealized_pnl: float
    gross_exposure: float
    net_exposure: float
    concentration_hhi: float
    active_positions: int
    active_strategies: int
    snapshot_at: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/balance", response_model=BalanceResponse)
async def get_balance(
    environment: str = Query(default="paper", description="Trading environment"),
) -> BalanceResponse:
    """Get the current portfolio balance."""
    svc = _get_service()
    balance = await svc.get_balance(environment)

    if balance is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No balance found for environment '{environment}'",
        )

    return BalanceResponse(
        environment=balance.environment,
        total_equity=float(balance.total_equity),
        available_balance=float(balance.available_balance),
        margin_used=float(balance.margin_used),
        unrealized_pnl=float(balance.unrealized_pnl),
        realized_pnl_today=float(balance.realized_pnl_today),
        peak_equity=float(balance.peak_equity),
        updated_at=balance.updated_at.isoformat(),
    )


@router.get("/equity", response_model=EquityResponse)
async def get_equity(
    environment: str = Query(default="paper", description="Trading environment"),
) -> EquityResponse:
    """Get just the equity number -- lightweight endpoint for the sizing service."""
    svc = _get_service()
    equity = await svc.get_equity(environment)
    clock = get_clock()
    return EquityResponse(
        environment=environment,
        total_equity=str(equity),
        timestamp=clock.now().isoformat(),
    )


@router.get("/positions", response_model=list[PositionResponse])
async def get_positions(
    environment: str = Query(default="paper", description="Trading environment"),
    symbol: str | None = Query(default=None, description="Filter by symbol"),
    strategy_id: str | None = Query(default=None, description="Filter by strategy ID"),
) -> list[PositionResponse]:
    """Get all positions with optional filters."""
    svc = _get_service()
    positions = await svc.get_positions(
        environment,
        symbol=symbol,
        strategy_id=strategy_id,
    )
    return [_position_to_response(p) for p in positions]


@router.get("/positions/{symbol}", response_model=list[PositionResponse])
async def get_positions_for_symbol(
    symbol: str,
    environment: str = Query(default="paper", description="Trading environment"),
) -> list[PositionResponse]:
    """Get all positions for a specific symbol across all strategies."""
    svc = _get_service()
    positions = await svc.get_positions(environment, symbol=symbol)
    if not positions:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No positions found for symbol '{symbol}' in '{environment}'",
        )
    return [_position_to_response(p) for p in positions]


@router.get("/analytics")
async def get_analytics(
    environment: str = Query(default="paper", description="Trading environment"),
) -> dict[str, Any]:
    """Get current portfolio analytics (exposure, concentration, etc.)."""
    svc = _get_service()
    analytics = await svc.get_analytics(environment)
    return analytics.model_dump(mode="json")


@router.get("/exposure", response_model=ExposureResponse)
async def get_exposure(
    environment: str = Query(default="paper", description="Trading environment"),
) -> ExposureResponse:
    """Get exposure breakdown by asset and strategy."""
    svc = _get_service()
    analytics = await svc.get_analytics(environment)
    clock = get_clock()

    return ExposureResponse(
        asset_exposures=[ae.model_dump(mode="json") for ae in analytics.asset_exposures],
        strategy_exposures=[se.model_dump(mode="json") for se in analytics.strategy_exposures],
        gross_exposure=str(analytics.gross_exposure),
        net_exposure=str(analytics.net_exposure),
        timestamp=clock.now().isoformat(),
    )


@router.get("/snapshots", response_model=list[SnapshotResponse])
async def get_snapshots(
    environment: str = Query(default="paper", description="Trading environment"),
    limit: int = Query(default=100, ge=1, le=1000, description="Max snapshots to return"),
    from_dt: str | None = Query(default=None, alias="from", description="Start datetime (ISO)"),
    to_dt: str | None = Query(default=None, alias="to", description="End datetime (ISO)"),
) -> list[SnapshotResponse]:
    """Get historical portfolio snapshots."""
    svc = _get_service()
    snapshots = await svc.get_snapshots(
        environment,
        limit=limit,
        from_dt=from_dt,
        to_dt=to_dt,
    )
    return [_snapshot_to_response(s) for s in snapshots]


@router.get("/allocation", response_model=list[AllocationResponse])
async def get_allocation(
    environment: str = Query(default="paper", description="Trading environment"),
) -> list[AllocationResponse]:
    """Get capital allocation state for all strategies."""
    svc = _get_service()
    allocations = await svc.get_allocation_states(environment)
    return [_allocation_to_response(a) for a in allocations]


@router.put("/allocation/{strategy_id}", response_model=AllocationResponse)
async def update_allocation(
    strategy_id: str,
    body: AllocationUpdateRequest,
) -> AllocationResponse:
    """Update the allocation weight for a strategy."""
    svc = _get_service()
    allocation = await svc.update_allocation(
        environment=body.environment,
        strategy_id=strategy_id,
        allocated_weight=body.allocated_weight,
        max_weight=body.max_weight,
    )
    return _allocation_to_response(allocation)


@router.post("/reset", status_code=status.HTTP_200_OK)
async def reset_portfolio(body: ResetRequest) -> dict[str, str]:
    """Reset portfolio to initial state (100k balance, no positions).

    Used for paper trading resets and testing. This is a destructive
    operation that closes all positions and resets the balance.
    """
    svc = _get_service()
    await svc.reset_portfolio(body.environment)
    return {
        "status": "reset",
        "environment": body.environment,
        "initial_equity": "100000",
    }


@router.post("/reconcile-to-exchange", status_code=status.HTTP_200_OK)
async def reconcile_to_exchange(body: ReconcileToExchangeRequest) -> dict[str, Any]:
    """Set canonical internal state to MATCH a provided exchange snapshot.

    Recovery for internal↔exchange drift that fail-closes the reconciliation
    gate (the 2026-06-29 testnet halt). Adopts exchange truth — flattens phantom
    positions, corrects matched ones, sets balance — WITHOUT placing any trade.
    The caller supplies a freshly-read exchange snapshot (e.g. live-execution
    ``GET /positions`` + ``/balance``). See
    ``scripts/reconcile_live_to_exchange.py`` for the operator flow.
    """
    svc = _get_service()
    result = await svc.reconcile_to_exchange(
        body.environment,
        total_equity=body.total_equity,
        available_balance=body.available_balance,
        exchange_positions=[p.model_dump() for p in body.positions],
        reason=body.reason,
    )
    return {"status": "reconciled", "environment": body.environment, **result}


@router.post("/checkpoints/refresh", status_code=status.HTTP_200_OK)
async def refresh_checkpoints(body: RefreshCheckpointsRequest) -> dict[str, Any]:
    """Re-anchor position checkpoints to the current canonical positions.

    Self-healing for live-execution-svc's checkpoint-anchored aggregator:
    reconciliation-svc calls this for symbols with no drift after a clean cycle,
    so the aggregator's replay window stays short and re-anchors automatically
    after external position changes — no manual reconcile needed.
    """
    svc = _get_service()
    result = await svc.refresh_checkpoints(body.environment, symbols=body.symbols or None)
    return {"status": "refreshed", "environment": body.environment, **result}


@router.post("/trailing/reanchor", status_code=status.HTTP_200_OK)
async def reanchor_trailing_stops(body: ReanchorTrailingRequest) -> dict[str, Any]:
    """Repair ATR trailing stops that are tighter than market noise.

    ``atr_at_entry`` is snapshotted upstream and on the live book landed at
    0.02%-0.2% of price, so a 2x trail exits on a minute of normal movement
    rather than on trend. Resets the ATR to ``entry_price x atr_pct_of_entry``
    and recomputes the trail. Manual orders trail on ``trail_distance_bps`` and
    are skipped. Defaults to a dry run.
    """
    svc = _get_service()
    result = await svc.reanchor_trailing_stops(
        body.environment,
        symbols=body.symbols or None,
        atr_pct_of_entry=body.atr_pct_of_entry,
        dry_run=body.dry_run,
    )
    return {"status": "reanchored", "environment": body.environment, **result}


@router.post("/trailing/clear", status_code=status.HTTP_200_OK)
async def clear_trailing_stops(body: ClearTrailingRequest) -> dict[str, Any]:
    """End the trail on open positions whose family no longer trails.

    Changing ``strategy_family_defaults`` governs only what future intents
    carry; a position opened under the old default keeps its trailing state on
    the row. Leaves ``barrier_state`` intact. Defaults to a dry run.
    """
    svc = _get_service()
    result = await svc.clear_trailing_stops(
        body.environment,
        strategy_ids=body.strategy_ids or None,
        dry_run=body.dry_run,
    )
    return {"status": "cleared", "environment": body.environment, **result}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _position_to_response(pos: Any) -> PositionResponse:
    """Convert a PortfolioPosition model to a response."""
    return PositionResponse(
        id=str(pos.id),
        environment=pos.environment,
        symbol=pos.symbol,
        strategy_id=pos.strategy_id,
        side=pos.side,
        quantity=float(pos.quantity),
        avg_entry_price=float(pos.avg_entry_price),
        current_price=float(pos.current_price),
        unrealized_pnl=float(pos.unrealized_pnl),
        realized_pnl=float(pos.realized_pnl),
        position_type=pos.position_type,
        opened_at=pos.opened_at.isoformat() if pos.opened_at else None,
        updated_at=pos.updated_at.isoformat(),
    )


def _snapshot_to_response(snap: Any) -> SnapshotResponse:
    """Convert a PortfolioSnapshot model to a response."""
    return SnapshotResponse(
        id=str(snap.id),
        environment=snap.environment,
        total_equity=float(snap.total_equity),
        available_balance=float(snap.available_balance),
        unrealized_pnl=float(snap.unrealized_pnl),
        gross_exposure=float(snap.gross_exposure),
        net_exposure=float(snap.net_exposure),
        concentration_hhi=snap.concentration_hhi,
        active_positions=snap.active_positions,
        active_strategies=snap.active_strategies,
        snapshot_at=snap.snapshot_at.isoformat(),
    )


def _allocation_to_response(alloc: Any) -> AllocationResponse:
    """Convert an AllocationState model to a response."""
    return AllocationResponse(
        environment=alloc.environment,
        strategy_id=alloc.strategy_id,
        allocated_weight=alloc.allocated_weight,
        current_weight=alloc.current_weight,
        max_weight=alloc.max_weight,
        updated_at=alloc.updated_at.isoformat(),
    )
