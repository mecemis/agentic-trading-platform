"""Reconciliation event payloads.

Emitted by ``reconciliation-svc`` at the end of each reconciliation
cycle (one ``CycleCompletedPayload``), plus one payload per detected
discrepancy. Consumers are:

* ``notification-svc`` — alerts on critical-severity discrepancies.
* ``audit-svc`` — immutable record of every cycle and discrepancy.
* Dashboard — operator surface over HTTP.

The payloads are deliberately JSON-stringified for the ``Decimal``
fields: the recipients (especially TS dashboards) can't round-trip
``Decimal`` accurately, and we want exact compare on the consumer side.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

DiscrepancyClass = Literal[
    "orphan_order",
    "missing_local",
    "position_drift",
    "balance_drift",
]
Severity = Literal["info", "warning", "critical"]


class ReconciliationCycleCompletedPayload(BaseModel):
    """Emitted once per reconciliation cycle, success or failure."""

    model_config = {"frozen": True}

    cycle_id: str
    environment: str
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)
    orders_checked: int = Field(ge=0)
    positions_checked: int = Field(ge=0)
    discrepancy_counts: dict[str, int] = Field(
        default_factory=dict,
        description="Counts keyed by discrepancy_class.",
    )
    status: Literal["completed", "errored"]
    error_message: str | None = None


class ReconciliationDiscrepancyPayload(BaseModel):
    """Emitted once per detected discrepancy.

    The same shape is used across all four discrepancy classes so
    downstream consumers route purely on ``discrepancy_class``. Fields
    that aren't meaningful for a given class are left ``None``.
    """

    model_config = {"frozen": True}

    discrepancy_id: str
    cycle_id: str | None
    environment: str
    discrepancy_class: DiscrepancyClass
    severity: Severity
    symbol: str | None = None
    client_order_id: str | None = None
    exchange_order_id: str | None = None
    expected_snapshot: dict[str, Any] | None = None
    exchange_snapshot: dict[str, Any] | None = None
    delta: dict[str, Any] | None = None
    detected_at: datetime
