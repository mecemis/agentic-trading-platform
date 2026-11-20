"""Read-only access to narrative-svc's materialized dashboard snapshots.

narrative-svc writes the rendered ``opportunities`` / ``capital_flows`` views to
``narrative.dashboard_snapshots`` (view_key, generated_at, payload) on its daily
ingest cycle. This adapter reads the latest payload per view (never writes) so
the analysis prompt sees exactly what the dashboard shows — no recomputation,
no cross-service HTTP call.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_observability import get_logger

logger = get_logger(__name__)

_LATEST_SNAPSHOT_SQL = text(
    """
    SELECT payload, generated_at
    FROM narrative.dashboard_snapshots
    WHERE view_key = :view_key
    ORDER BY generated_at DESC
    LIMIT 1
    """
)


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One materialized view payload + when narrative-svc generated it."""

    payload: dict[str, Any]
    generated_at: datetime


class SnapshotReader:
    """Latest-per-view reader over ``narrative.dashboard_snapshots``."""

    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def latest(self, view_key: str) -> Snapshot | None:
        """Latest snapshot for ``view_key``; None when none exists or on error."""
        try:
            async with self._session_factory() as session:
                row = (await session.execute(_LATEST_SNAPSHOT_SQL, {"view_key": view_key})).first()
        except Exception as exc:  # noqa: BLE001 — a read failure must not 500 the endpoint
            logger.warning("narrative_snapshot_read_failed", view_key=view_key, error=str(exc))
            return None
        if row is None:
            return None
        payload, generated_at = row
        if not isinstance(payload, dict):
            return None
        return Snapshot(payload=payload, generated_at=generated_at)

    async def opportunities(self) -> Snapshot | None:
        return await self.latest("opportunities")

    async def capital_flows(self) -> Snapshot | None:
        return await self.latest("capital_flows")

    async def radar(self) -> Snapshot | None:
        return await self.latest("radar")

    async def portfolios(self) -> Snapshot | None:
        return await self.latest("portfolios")


def find_token(opportunities: dict[str, Any], token_id: str) -> dict[str, Any] | None:
    """Locate one token in the opportunities payload by id or symbol (case-insensitive)."""
    needle = token_id.strip().lower()
    tokens: list[dict[str, Any]] = opportunities.get("tokens", [])
    for token in tokens:
        if str(token.get("id", "")).lower() == needle:
            return token
        if str(token.get("symbol", "")).lower() == needle:
            return token
    return None


def find_narrative(radar: dict[str, Any], narrative_id: str) -> dict[str, Any] | None:
    """Locate one narrative in the radar payload by id or name (case-insensitive)."""
    needle = narrative_id.strip().lower()
    narratives: list[dict[str, Any]] = radar.get("narratives", [])
    for narrative in narratives:
        if str(narrative.get("id", "")).lower() == needle:
            return narrative
        if str(narrative.get("name", "")).lower() == needle:
            return narrative
    return None


def find_portfolio(portfolios: dict[str, Any], template: str) -> tuple[str, dict[str, Any]] | None:
    """Locate one suggested portfolio by template name (case-insensitive).

    Returns the ``(canonical_name, portfolio)`` pair, or None when absent.
    """
    needle = template.strip().lower()
    books: dict[str, Any] = portfolios.get("portfolios", {})
    for name, book in books.items():
        if str(name).lower() == needle:
            return name, book
    return None
