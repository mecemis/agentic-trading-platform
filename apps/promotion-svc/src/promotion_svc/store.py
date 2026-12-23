"""Candidate store implementations for promotion-svc.

Two implementations satisfy the ``CandidateStore`` Protocol:

* :class:`InMemoryCandidateStore` — process-local dict-backed store. Used
  by unit tests and by local-dev runs where spinning up Postgres would
  be overkill. Candidates are lost on restart.
* :class:`PostgresCandidateStore` — durable SQLAlchemy-backed store
  against the ``strategies.promotion_candidates`` +
  ``strategies.promotion_candidate_artifacts`` tables added in migration
  0005. This is the only acceptable store for anything running past
  "local hacking".

Both stores expose the **same async interface** — route handlers await
every call. Keeping the contract async means swapping to a durable
backend does not require touching routes.

Serialization notes
-------------------
* ``CandidateLineage`` is serialised as a small JSONB object.
* ``CandidateArtifact`` stores the ``EvaluationReport`` + ``gate_results``
  as JSONB rather than normalised columns. Metrics are under active
  development; schema flexibility here avoids a migration per new metric.
* ``approved_at`` is stored as an ISO string (the dataclass uses a
  string) rather than ``TIMESTAMPTZ`` so we faithfully round-trip what
  the service produced.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from evaluation_svc.metrics import EvaluationReport, GateResult
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from sqlalchemy import RowMapping, TextClause

from platform_observability import get_logger
from promotion_svc.candidates import (
    CandidateArtifact,
    CandidateLineage,
    StrategyCandidate,
)

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


class CandidateStore(Protocol):
    """Async persistence interface for promotion candidates.

    All methods are async so route handlers can await them uniformly.
    Implementations must be safe to call from multiple concurrent
    request coroutines — the Postgres impl achieves this by opening
    a fresh session per call; the in-memory impl is single-threaded
    by construction (asyncio).
    """

    async def save(self, candidate: StrategyCandidate) -> None: ...

    async def get(self, candidate_id: str) -> StrategyCandidate | None: ...

    async def list_all(self) -> list[StrategyCandidate]: ...

    async def exists_by_identity(self, strategy_family: str, name: str, version: str) -> bool: ...

    async def get_by_identity(self, strategy_family: str, name: str, version: str) -> StrategyCandidate | None: ...


# ---------------------------------------------------------------------------
# In-memory store — dev/test only
# ---------------------------------------------------------------------------


class InMemoryCandidateStore:
    """Dict-backed candidate store for local/dev/test use only.

    Not durable — data is lost on process exit. Production must inject
    :class:`PostgresCandidateStore`.
    """

    def __init__(self) -> None:
        self._by_id: dict[str, StrategyCandidate] = {}

    async def save(self, candidate: StrategyCandidate) -> None:
        self._by_id[candidate.candidate_id] = candidate

    async def get(self, candidate_id: str) -> StrategyCandidate | None:
        return self._by_id.get(candidate_id)

    async def list_all(self) -> list[StrategyCandidate]:
        return list(self._by_id.values())

    async def exists_by_identity(self, strategy_family: str, name: str, version: str) -> bool:
        return await self.get_by_identity(strategy_family, name, version) is not None

    async def get_by_identity(self, strategy_family: str, name: str, version: str) -> StrategyCandidate | None:
        for c in self._by_id.values():
            if c.strategy_family == strategy_family and c.name == name and c.version == version:
                return c
        return None


# ---------------------------------------------------------------------------
# Postgres-backed store
# ---------------------------------------------------------------------------


def _lineage_to_json(lineage: CandidateLineage) -> dict[str, Any]:
    return {
        "parent_strategy_id": lineage.parent_strategy_id,
        "parent_candidate_id": lineage.parent_candidate_id,
        "origin": lineage.origin,
        "mutation_description": lineage.mutation_description,
    }


def _lineage_from_json(data: dict[str, Any] | None) -> CandidateLineage:
    data = data or {}
    return CandidateLineage(
        parent_strategy_id=data.get("parent_strategy_id"),
        parent_candidate_id=data.get("parent_candidate_id"),
        origin=str(data.get("origin", "unknown")),
        mutation_description=str(data.get("mutation_description", "")),
    )


def _report_to_json(report: EvaluationReport | None) -> dict[str, Any]:
    # An approval that skipped the gates has no report: stored as {}.
    return dataclasses.asdict(report) if report is not None else {}


def _report_from_json(data: dict[str, Any]) -> EvaluationReport | None:
    if not data:
        return None
    # ``EvaluationReport`` is a frozen dataclass — ** unpacking works
    # as long as all fields are present. ``drift_flags`` defaults to
    # [] elsewhere in the code; fall back if missing.
    safe = dict(data)
    safe.setdefault("drift_flags", [])
    return EvaluationReport(**safe)


def _gate_to_json(gate: GateResult) -> dict[str, Any]:
    return dataclasses.asdict(gate)


def _gate_from_json(data: dict[str, Any]) -> GateResult:
    return GateResult(
        passed=bool(data.get("passed", False)),
        gate_name=str(data.get("gate_name", "")),
        criteria=dict(data.get("criteria", {})),
        actual=dict(data.get("actual", {})),
        reason=data.get("reason"),
    )


class PostgresCandidateStore:
    """Durable candidate store backed by Postgres.

    The store opens a new :class:`AsyncSession` per public call. This
    is simpler than threading a session through every route handler
    and keeps each route's DB work as an atomic commit, which matches
    how the in-memory store already behaves.

    Upsert semantics: :meth:`save` uses ``INSERT ... ON CONFLICT``
    keyed on ``candidate_id`` so the same code path handles both
    "create" and "advance"/"approve" writes. Artifacts for a candidate
    are replaced wholesale on each save — keeping the wire
    representation identical to the in-memory store (the service
    rebuilds the full candidate snapshot on every mutation).
    """

    # Raw SQL is used rather than ORM models so this module doesn't
    # have to declare SQLAlchemy model classes; the migration is the
    # source of truth for schema, and the typed ``StrategyCandidate``
    # dataclass is the source of truth in Python.

    _CANDIDATES_TABLE = "strategies.promotion_candidates"
    _ARTIFACTS_TABLE = "strategies.promotion_candidate_artifacts"

    def __init__(
        self,
        session_factory: Callable[[], AsyncSession],
    ) -> None:
        self._session_factory = session_factory

    # -- writes -------------------------------------------------------------

    async def save(self, candidate: StrategyCandidate) -> None:
        async with self._session_factory() as session:
            await self._upsert_candidate(session, candidate)
            await self._replace_artifacts(session, candidate)
            await session.commit()

    # -- reads --------------------------------------------------------------

    async def get(self, candidate_id: str) -> StrategyCandidate | None:
        async with self._session_factory() as session:
            row = await self._fetch_candidate_row(session, candidate_id=candidate_id)
            if row is None:
                return None
            artifacts = await self._fetch_artifacts(session, candidate_id)
            return self._row_to_candidate(row, artifacts)

    async def list_all(self) -> list[StrategyCandidate]:
        async with self._session_factory() as session:
            result = await session.execute(_sql(f"SELECT * FROM {self._CANDIDATES_TABLE} ORDER BY created_at ASC"))
            rows = result.mappings().all()
            candidates: list[StrategyCandidate] = []
            for row in rows:
                artifacts = await self._fetch_artifacts(session, row["candidate_id"])
                candidates.append(self._row_to_candidate(row, artifacts))
            return candidates

    async def exists_by_identity(self, strategy_family: str, name: str, version: str) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                _sql(
                    f"SELECT 1 FROM {self._CANDIDATES_TABLE} "
                    "WHERE strategy_family = :family AND name = :name AND version = :version "
                    "LIMIT 1"
                ),
                {"family": strategy_family, "name": name, "version": version},
            )
            return result.first() is not None

    async def get_by_identity(self, strategy_family: str, name: str, version: str) -> StrategyCandidate | None:
        async with self._session_factory() as session:
            result = await session.execute(
                _sql(
                    f"SELECT * FROM {self._CANDIDATES_TABLE} "
                    "WHERE strategy_family = :family AND name = :name AND version = :version "
                    "LIMIT 1"
                ),
                {"family": strategy_family, "name": name, "version": version},
            )
            row = result.mappings().first()
            if row is None:
                return None
            artifacts = await self._fetch_artifacts(session, row["candidate_id"])
            return self._row_to_candidate(row, artifacts)

    # -- helpers ------------------------------------------------------------

    async def _upsert_candidate(self, session: AsyncSession, candidate: StrategyCandidate) -> None:
        # ON CONFLICT DO UPDATE lets save() handle both insert and the
        # "immutable dataclass replacement" pattern the service uses.
        await session.execute(
            _sql(
                f"""
                INSERT INTO {self._CANDIDATES_TABLE} (
                    candidate_id, strategy_family, name, version,
                    parameters, parameter_bounds, symbols, lineage,
                    current_stage, is_active, rejection_reason,
                    approved_by, approved_at, updated_at
                ) VALUES (
                    :candidate_id, :strategy_family, :name, :version,
                    CAST(:parameters AS JSONB), CAST(:parameter_bounds AS JSONB),
                    CAST(:symbols AS JSONB), CAST(:lineage AS JSONB),
                    :current_stage, :is_active, :rejection_reason,
                    :approved_by, :approved_at, NOW()
                )
                ON CONFLICT (candidate_id) DO UPDATE SET
                    strategy_family = EXCLUDED.strategy_family,
                    name = EXCLUDED.name,
                    version = EXCLUDED.version,
                    parameters = EXCLUDED.parameters,
                    parameter_bounds = EXCLUDED.parameter_bounds,
                    symbols = EXCLUDED.symbols,
                    lineage = EXCLUDED.lineage,
                    current_stage = EXCLUDED.current_stage,
                    is_active = EXCLUDED.is_active,
                    rejection_reason = EXCLUDED.rejection_reason,
                    approved_by = EXCLUDED.approved_by,
                    approved_at = EXCLUDED.approved_at,
                    updated_at = NOW()
                """
            ),
            {
                "candidate_id": candidate.candidate_id,
                "strategy_family": candidate.strategy_family,
                "name": candidate.name,
                "version": candidate.version,
                "parameters": _json_dumps(candidate.parameters),
                "parameter_bounds": _json_dumps(candidate.parameter_bounds),
                "symbols": _json_dumps(list(candidate.symbols)),
                "lineage": _json_dumps(_lineage_to_json(candidate.lineage)),
                "current_stage": candidate.current_stage,
                "is_active": candidate.is_active,
                "rejection_reason": candidate.rejection_reason,
                "approved_by": candidate.approved_by,
                "approved_at": candidate.approved_at,
            },
        )

    async def _replace_artifacts(self, session: AsyncSession, candidate: StrategyCandidate) -> None:
        # Replace the artifact set wholesale. The in-memory store
        # rebuilds the candidate object each time (see advance_candidate
        # in candidates.py), so "replace" is the semantically faithful
        # thing to do — it also matches what the ORM would do with
        # a delete-orphan cascade.
        await session.execute(
            _sql(f"DELETE FROM {self._ARTIFACTS_TABLE} WHERE candidate_id = :cid"),
            {"cid": candidate.candidate_id},
        )
        for sequence, artifact in enumerate(candidate.artifacts):
            await session.execute(
                _sql(
                    f"""
                    INSERT INTO {self._ARTIFACTS_TABLE} (
                        candidate_id, sequence, artifact_id, artifact_type, stage,
                        evaluation_report, gate_results, metadata_json, created_at_iso
                    ) VALUES (
                        :candidate_id, :sequence, :artifact_id, :artifact_type, :stage,
                        CAST(:evaluation_report AS JSONB),
                        CAST(:gate_results AS JSONB),
                        CAST(:metadata_json AS JSONB),
                        :created_at_iso
                    )
                    """
                ),
                {
                    "candidate_id": candidate.candidate_id,
                    "sequence": sequence,
                    "artifact_id": artifact.artifact_id,
                    "artifact_type": artifact.artifact_type,
                    "stage": artifact.stage,
                    "evaluation_report": _json_dumps(_report_to_json(artifact.evaluation_report)),
                    "gate_results": _json_dumps([_gate_to_json(g) for g in artifact.gate_results]),
                    "metadata_json": _json_dumps(artifact.metadata),
                    "created_at_iso": artifact.created_at or "",
                },
            )

    async def _fetch_candidate_row(self, session: AsyncSession, *, candidate_id: str) -> RowMapping | None:
        result = await session.execute(
            _sql(f"SELECT * FROM {self._CANDIDATES_TABLE} WHERE candidate_id = :cid"),
            {"cid": candidate_id},
        )
        return result.mappings().first()

    async def _fetch_artifacts(self, session: AsyncSession, candidate_id: str) -> list[CandidateArtifact]:
        result = await session.execute(
            _sql(f"SELECT * FROM {self._ARTIFACTS_TABLE} WHERE candidate_id = :cid ORDER BY sequence ASC"),
            {"cid": candidate_id},
        )
        artifacts: list[CandidateArtifact] = []
        for row in result.mappings().all():
            artifacts.append(
                CandidateArtifact(
                    artifact_id=row["artifact_id"],
                    artifact_type=row["artifact_type"],
                    stage=row["stage"],
                    evaluation_report=_report_from_json(dict(row["evaluation_report"] or {})),
                    gate_results=[_gate_from_json(g) for g in (row["gate_results"] or [])],
                    metadata=dict(row["metadata_json"] or {}),
                    created_at=row["created_at_iso"] or "",
                )
            )
        return artifacts

    def _row_to_candidate(self, row: RowMapping, artifacts: list[CandidateArtifact]) -> StrategyCandidate:
        return StrategyCandidate(
            candidate_id=row["candidate_id"],
            strategy_family=row["strategy_family"],
            name=row["name"],
            version=row["version"],
            parameters=dict(row["parameters"] or {}),
            parameter_bounds=dict(row["parameter_bounds"] or {}),
            symbols=list(row["symbols"] or []),
            lineage=_lineage_from_json(row["lineage"]),
            current_stage=row["current_stage"],
            is_active=bool(row["is_active"]),
            rejection_reason=row["rejection_reason"],
            artifacts=list(artifacts),
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
        )


# ---------------------------------------------------------------------------
# Tiny helpers kept private
# ---------------------------------------------------------------------------


def _sql(query: str) -> TextClause:
    # Import-lazy to avoid paying SQLAlchemy import cost for tests that
    # only exercise InMemoryCandidateStore.
    from sqlalchemy import text

    return text(query)


def _json_dumps(obj: Any) -> str:
    # Use canonical JSON so identical dicts hash identically in Postgres.
    import json

    return json.dumps(obj, sort_keys=True, default=str)


# ``select`` and ``pg_insert`` are re-exported to keep the imports the
# tests' module-scanning fixtures expect; they're not otherwise used
# in this file but their presence documents intent.
__all__ = [
    "CandidateStore",
    "InMemoryCandidateStore",
    "PostgresCandidateStore",
]

_ = (select, pg_insert)
