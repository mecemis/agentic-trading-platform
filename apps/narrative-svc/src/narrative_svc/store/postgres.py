"""Postgres-backed point-in-time feature store.

Append-only / bitemporal against ``narrative.observations`` (migration 0024).
Idempotent on the natural key via ON CONFLICT; a later ``ingested_at`` supersedes
an earlier reading (matching the in-memory store). Reads answer "latest as of T".
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from narrative_svc.models import Observation
from narrative_svc.store.tables import NATURAL_KEY
from narrative_svc.store.tables import observations as obs_t

# Rows per INSERT. 8 columns/row, so <= 4095 keeps us under asyncpg's 32767
# bind-parameter limit. 1000 is a safe, comfortably-batched value. Without this,
# a large source (e.g. DeFiLlama's ~12k protocols) blows the limit and is lost.
_INSERT_CHUNK = 1000


def _to_obs(m: Any) -> Observation:
    return Observation(
        source=m["source"],
        entity_type=m["entity_type"],
        entity_id=m["entity_id"],
        metric=m["metric"],
        value=m["value"],
        observed_at=m["observed_at"],
        ingested_at=m["ingested_at"],
        meta=m["meta"] or {},
    )


def _dedupe_by_natural_key(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse rows sharing a natural key (last-wins). ``ON CONFLICT DO UPDATE``
    cannot affect the same row twice in one statement, and a token can appear in
    several drilled narratives -> identical (source, type, id, metric, observed_at)."""
    deduped: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in rows:
        deduped[(r["source"], r["entity_type"], r["entity_id"], r["metric"], r["observed_at"])] = r
    return list(deduped.values())


class PostgresFeatureStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def append(self, observations: Iterable[Observation]) -> int:
        rows = [
            {
                "source": o.source,
                "entity_type": o.entity_type,
                "entity_id": o.entity_id,
                "metric": o.metric,
                "value": o.value,
                "observed_at": o.observed_at,
                "ingested_at": o.ingested_at,
                "meta": o.meta,
            }
            for o in observations
        ]
        rows = _dedupe_by_natural_key(rows)
        if not rows:
            return 0
        new_rows = 0
        async with self._sessionmaker() as session:
            for start in range(0, len(rows), _INSERT_CHUNK):
                insert_stmt = pg_insert(obs_t).values(rows[start : start + _INSERT_CHUNK])
                result = await session.execute(
                    insert_stmt.on_conflict_do_update(
                        index_elements=NATURAL_KEY,
                        set_={
                            "value": insert_stmt.excluded.value,
                            "ingested_at": insert_stmt.excluded.ingested_at,
                            "meta": insert_stmt.excluded.meta,
                        },
                        where=insert_stmt.excluded.ingested_at > obs_t.c.ingested_at,
                    ).returning(sa.literal_column("(xmax = 0)", type_=sa.Boolean).label("inserted"))
                )
                new_rows += sum(1 for m in result.mappings() if m["inserted"])
            await session.commit()
        return new_rows

    async def latest(
        self, entity_type: str, entity_id: str, metric: str, as_of: datetime | None = None
    ) -> Observation | None:
        query = select(obs_t).where(
            obs_t.c.entity_type == entity_type,
            obs_t.c.entity_id == entity_id,
            obs_t.c.metric == metric,
        )
        if as_of is not None:
            query = query.where(obs_t.c.observed_at <= as_of)
        query = query.order_by(obs_t.c.observed_at.desc()).limit(1)
        async with self._sessionmaker() as session:
            row = (await session.execute(query)).mappings().first()
        return _to_obs(row) if row else None

    async def history(
        self,
        entity_type: str,
        entity_id: str,
        metric: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[Observation]:
        query = select(obs_t).where(
            obs_t.c.entity_type == entity_type,
            obs_t.c.entity_id == entity_id,
            obs_t.c.metric == metric,
        )
        if since is not None:
            query = query.where(obs_t.c.observed_at >= since)
        if until is not None:
            query = query.where(obs_t.c.observed_at <= until)
        query = query.order_by(obs_t.c.observed_at.asc())
        async with self._sessionmaker() as session:
            rows = (await session.execute(query)).mappings().all()
        return [_to_obs(m) for m in rows]

    async def entities(self, entity_type: str, as_of: datetime | None = None) -> list[str]:
        query = select(obs_t.c.entity_id).where(obs_t.c.entity_type == entity_type)
        if as_of is not None:
            query = query.where(obs_t.c.observed_at <= as_of)
        query = query.distinct().order_by(obs_t.c.entity_id)
        async with self._sessionmaker() as session:
            rows = (await session.execute(query)).all()
        return [r[0] for r in rows]
