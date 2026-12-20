"""Audit query endpoints.

Read-only endpoints for querying the immutable audit log.
Supports filtering by event type, source, actor, target, time range,
and trace ID for signal chain forensics.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select, true

from audit_svc.models import AuditEvent
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class AuditEventResponse(BaseModel):
    """Single audit event response.

    Wire format keeps ``metadata`` as the JSON key (the operator-
    facing contract). The ORM source attribute is ``event_metadata``
    (renamed because ``metadata`` is reserved by SQLAlchemy's
    DeclarativeBase) — Pydantic's ``alias`` + ``populate_by_name``
    bridge the two without changing the JSON shape clients see.
    """

    model_config = {
        "from_attributes": True,
        "populate_by_name": True,
    }

    id: int
    event_id: str
    event_type: str
    source: str
    environment: str
    trace_id: str | None
    actor: str | None
    action: str
    target: str | None
    payload: dict[str, Any]
    metadata: dict[str, Any] = Field(
        validation_alias="event_metadata",
        serialization_alias="metadata",
    )
    created_at: datetime


class AuditEventListResponse(BaseModel):
    """Paginated list of audit events."""

    items: list[AuditEventResponse]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Query endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/events",
    response_model=AuditEventListResponse,
    summary="Query audit log",
    description=(
        "Query the audit log with optional filters. Results are ordered by creation time descending (newest first)."
    ),
)
async def list_events(
    event_type: str | None = Query(default=None, description="Filter by event type (exact match)"),
    source: str | None = Query(default=None, description="Filter by source service"),
    actor: str | None = Query(default=None, description="Filter by actor (operator/agent)"),
    target: str | None = Query(default=None, description="Filter by target (strategy_id, symbol, etc.)"),
    environment: str | None = Query(default=None, description="Filter by trading environment"),
    from_time: datetime | None = Query(default=None, description="Start of time range (inclusive, ISO format)"),
    to_time: datetime | None = Query(default=None, description="End of time range (inclusive, ISO format)"),
    limit: int = Query(default=50, ge=1, le=500, description="Maximum results"),
    offset: int = Query(default=0, ge=0, description="Results offset"),
) -> AuditEventListResponse:
    """Query audit events with optional filters and pagination."""
    async with get_session() as session:
        conditions = []

        if event_type is not None:
            conditions.append(AuditEvent.event_type == event_type)
        if source is not None:
            conditions.append(AuditEvent.source == source)
        if actor is not None:
            conditions.append(AuditEvent.actor == actor)
        if target is not None:
            conditions.append(AuditEvent.target == target)
        if environment is not None:
            conditions.append(AuditEvent.environment == environment)
        if from_time is not None:
            conditions.append(AuditEvent.created_at >= from_time)
        if to_time is not None:
            conditions.append(AuditEvent.created_at <= to_time)

        where_clause = and_(*conditions) if conditions else true()

        # Get total count
        count_stmt = select(func.count(AuditEvent.id)).where(where_clause)
        count_result = await session.execute(count_stmt)
        total = count_result.scalar_one()

        # Get paginated results
        query = (
            select(AuditEvent).where(where_clause).order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset)
        )
        result = await session.execute(query)
        events = result.scalars().all()

        return AuditEventListResponse(
            items=[AuditEventResponse.model_validate(e) for e in events],
            total=total,
            limit=limit,
            offset=offset,
        )


_INTENT_EVENT_TYPES = {
    "approved": ("signal.intent.approved",),
    "rejected": ("signal.intent.rejected",),
}


class IntentAuditResponse(BaseModel):
    """One intent verdict extracted from the audit log."""

    verdict: str  # approved | rejected
    created_at: datetime
    intent_id: str | None
    symbol: str
    direction: str | None
    strategy_id: str | None
    quantity: str | None
    reason: str | None


class IntentAuditListResponse(BaseModel):
    """Intent verdicts for one symbol, ascending by created_at."""

    intents: list[IntentAuditResponse]
    count: int


@router.get(
    "/intents",
    response_model=IntentAuditListResponse,
    summary="Intent verdicts for one symbol (chart overlay)",
    description=(
        "signal.intent.approved / signal.intent.rejected events for one "
        "symbol, ascending by created_at, at most `limit` most-recent rows "
        "within the range. The audit log is the only durable record of "
        "intent verdicts (trading.trade_intents was never populated)."
    ),
)
async def list_intents(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    environment: str | None = Query(default=None, description="Filter by trading environment"),
    verdict: str | None = Query(default=None, description="approved or rejected (default both)"),
    from_time: datetime | None = Query(default=None, alias="from", description="Inclusive lower bound"),
    to_time: datetime | None = Query(default=None, alias="to", description="Exclusive upper bound"),
    limit: int = Query(default=500, ge=1, le=2000),
) -> IntentAuditListResponse:
    """Query intent verdict events for a symbol, ascending."""
    if verdict is not None and verdict not in _INTENT_EVENT_TYPES:
        raise HTTPException(status_code=422, detail=f"verdict must be one of: {sorted(_INTENT_EVENT_TYPES)}")
    event_types = (
        _INTENT_EVENT_TYPES[verdict]
        if verdict is not None
        else tuple(t for types in _INTENT_EVENT_TYPES.values() for t in types)
    )

    async with get_session() as session:
        conditions = [
            AuditEvent.event_type.in_(event_types),
            AuditEvent.payload["symbol"].astext == symbol,
        ]
        if environment is not None:
            conditions.append(AuditEvent.environment == environment)
        if from_time is not None:
            conditions.append(AuditEvent.created_at >= from_time)
        if to_time is not None:
            conditions.append(AuditEvent.created_at < to_time)

        # Most recent N first, then ascending for the chart timeline.
        query = select(AuditEvent).where(and_(*conditions)).order_by(AuditEvent.created_at.desc()).limit(limit)
        result = await session.execute(query)
        events = list(result.scalars().all())
        events.reverse()

    intents = [
        IntentAuditResponse(
            verdict="rejected" if event.event_type.endswith("rejected") else "approved",
            created_at=event.created_at,
            intent_id=event.payload.get("intent_id"),
            symbol=symbol,
            direction=event.payload.get("direction"),
            strategy_id=event.payload.get("strategy_id"),
            quantity=event.payload.get("quantity"),
            reason=event.payload.get("rejection_reason"),
        )
        for event in events
    ]
    return IntentAuditListResponse(intents=intents, count=len(intents))


@router.get(
    "/events/{event_id}",
    response_model=AuditEventResponse,
    summary="Get a single audit event",
    description="Retrieve a single audit event by its event ID.",
)
async def get_event(event_id: str) -> AuditEventResponse:
    """Get a single audit event by event_id."""
    async with get_session() as session:
        query = select(AuditEvent).where(AuditEvent.event_id == event_id)
        result = await session.execute(query)
        event = result.scalar_one_or_none()

        if event is None:
            raise HTTPException(
                status_code=404,
                detail=f"Audit event not found: {event_id}",
            )

        return AuditEventResponse.model_validate(event)


@router.get(
    "/trail/{trace_id}",
    response_model=list[AuditEventResponse],
    summary="Get audit trail for a trace ID",
    description=(
        "Retrieve all audit events associated with a trace ID. "
        "Useful for signal chain forensics — tracing an intent from "
        "creation through sizing, risk approval, and execution."
    ),
)
async def get_audit_trail(trace_id: str) -> list[AuditEventResponse]:
    """Get all audit events for a given trace ID, ordered chronologically."""
    async with get_session() as session:
        query = select(AuditEvent).where(AuditEvent.trace_id == trace_id).order_by(AuditEvent.created_at.asc())
        result = await session.execute(query)
        events = result.scalars().all()

        if not events:
            raise HTTPException(
                status_code=404,
                detail=f"No audit events found for trace_id: {trace_id}",
            )

        return [AuditEventResponse.model_validate(e) for e in events]
