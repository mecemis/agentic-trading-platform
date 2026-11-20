"""Materialized dashboard-snapshot store.

The read API recomputes scoring + membership from the point-in-time observation
store on every request, which is fine for a daily-refresh monitor but slow
(~10-15s cold) for interactive use. The daily ingest cycle already renders the
radar / opportunities / portfolios / per-narrative-token views; this store
persists those rendered payloads so the API can serve the latest snapshot
directly (sub-second) instead of recomputing.

Read-only / advisory: snapshots are a cache of already-public read output, not
trading state. Keyed by ``view_key`` with the most recently ``generated_at``
snapshot winning — exactly one logical "latest" per view.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from narrative_svc.store.postgres import PostgresFeatureStore
from narrative_svc.store.tables import dashboard_snapshots as snap_t


@dataclass(frozen=True)
class DashboardSnapshot:
    """One rendered dashboard view as produced by the ingest cycle."""

    view_key: str
    generated_at: datetime
    payload: dict[str, Any]


class SnapshotStore(Protocol):
    """Latest-wins store of rendered dashboard views."""

    async def put(self, view_key: str, generated_at: datetime, payload: dict[str, Any]) -> None:
        """Persist the rendered payload for ``view_key`` at ``generated_at``."""
        ...

    async def latest(self, view_key: str) -> DashboardSnapshot | None:
        """Most recently generated snapshot for ``view_key`` (or None)."""
        ...


class InMemorySnapshotStore:
    """In-memory snapshot store for tests and local development."""

    def __init__(self) -> None:
        self._by_view: dict[str, DashboardSnapshot] = {}

    async def put(self, view_key: str, generated_at: datetime, payload: dict[str, Any]) -> None:
        existing = self._by_view.get(view_key)
        if existing is None or generated_at >= existing.generated_at:
            self._by_view[view_key] = DashboardSnapshot(view_key, generated_at, payload)

    async def latest(self, view_key: str) -> DashboardSnapshot | None:
        return self._by_view.get(view_key)


class PostgresSnapshotStore:
    """Postgres-backed snapshot store on ``narrative.dashboard_snapshots`` (0025).

    Idempotent on the natural key ``(view_key, generated_at)``; re-running a cycle
    at the same ``generated_at`` overwrites that payload. ``latest`` reads the row
    with the greatest ``generated_at`` for the view.
    """

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def put(self, view_key: str, generated_at: datetime, payload: dict[str, Any]) -> None:
        insert_stmt = pg_insert(snap_t).values(view_key=view_key, generated_at=generated_at, payload=payload)
        async with self._sessionmaker() as session:
            await session.execute(
                insert_stmt.on_conflict_do_update(
                    index_elements=["view_key", "generated_at"],
                    set_={"payload": insert_stmt.excluded.payload},
                )
            )
            await session.commit()

    async def latest(self, view_key: str) -> DashboardSnapshot | None:
        query = (
            select(snap_t.c.view_key, snap_t.c.generated_at, snap_t.c.payload)
            .where(snap_t.c.view_key == view_key)
            .order_by(snap_t.c.generated_at.desc())
            .limit(1)
        )
        async with self._sessionmaker() as session:
            row = (await session.execute(query)).mappings().first()
        if row is None:
            return None
        return DashboardSnapshot(row["view_key"], row["generated_at"], row["payload"])


def make_postgres_backends(
    database_url: str, *, echo: bool = False
) -> tuple[PostgresFeatureStore, PostgresSnapshotStore, AsyncEngine]:
    """Build the feature store + snapshot store sharing one engine/pool.

    The caller owns the engine and must dispose it (``await engine.dispose()``).
    """
    engine = create_async_engine(database_url, pool_pre_ping=True, echo=echo)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    return PostgresFeatureStore(sessionmaker), PostgresSnapshotStore(sessionmaker), engine
