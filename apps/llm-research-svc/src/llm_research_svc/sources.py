"""Operator-added LLM sources: persisted, then applied to the registry and control.

Each source is an OpenAI-compatible API (see :mod:`platform_llm.custom_sources`
for what may be added and why its key stays in the environment). Rows live in
``research.llm_sources``; the manager writes the row first and then swaps the
new set into the backend registry and the runtime control, so the dashboard's
source and model pickers offer it within the same request.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any, Protocol

from platform_llm.custom_sources import CustomSource, build_source_client, key_env_name, source_api_key
from platform_llm.metrics import LLMMetrics
from platform_llm.registry import BackendSpec, LLMBackendRegistry
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.control import ResearchControl
from llm_research_svc.task_llm import TaskRouting
from platform_observability import get_logger

logger = get_logger(__name__)


class SourceNotFoundError(LookupError):
    """No source with that name."""


class SourceInUseError(ValueError):
    """The source is the active backend or an AI job's pick; switch away before deleting it."""


class SourceStore(Protocol):
    async def list(self) -> list[CustomSource]: ...

    async def upsert(self, source: CustomSource) -> None: ...

    async def delete(self, name: str) -> bool: ...


class InMemorySourceStore:
    """Process-local store for tests and DB-less runs."""

    def __init__(self, sources: list[CustomSource] | None = None) -> None:
        self._sources = {s.name: s for s in sources or []}

    async def list(self) -> list[CustomSource]:
        return sorted(self._sources.values(), key=lambda s: s.name)

    async def upsert(self, source: CustomSource) -> None:
        self._sources = {**self._sources, source.name: source}

    async def delete(self, name: str) -> bool:
        if name not in self._sources:
            return False
        self._sources = {k: v for k, v in self._sources.items() if k != name}
        return True


class PostgresSourceStore:
    """``research.llm_sources``: one row per source, keyed by name."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list(self) -> list[CustomSource]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    text("SELECT name, base_url, models, structured_output FROM research.llm_sources ORDER BY name")
                )
            ).mappings()
            return [_row_to_source(row) for row in rows]

    async def upsert(self, source: CustomSource) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO research.llm_sources (name, base_url, models, structured_output)
                    VALUES (:name, :base_url, CAST(:models AS jsonb), :structured_output)
                    ON CONFLICT (name) DO UPDATE
                    SET base_url = :base_url, models = CAST(:models AS jsonb),
                        structured_output = :structured_output, updated_at = now()
                    """
                ),
                {
                    "name": source.name,
                    "base_url": source.base_url,
                    "models": json.dumps(list(source.models)),
                    "structured_output": source.structured_output,
                },
            )
            await session.commit()

    async def delete(self, name: str) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                text("DELETE FROM research.llm_sources WHERE name = :name RETURNING name"), {"name": name}
            )
            deleted = result.first() is not None
            await session.commit()
            return deleted


def _row_to_source(row: RowMapping) -> CustomSource:
    models = row["models"]
    if isinstance(models, str):
        models = json.loads(models)
    return CustomSource(
        name=row["name"],
        base_url=row["base_url"],
        models=tuple(models),
        structured_output=row["structured_output"],
    )


class SourceManager:
    """Keeps the stored sources, the backend registry and the control in step."""

    def __init__(
        self,
        *,
        store: SourceStore,
        registry: LLMBackendRegistry,
        control: ResearchControl,
        timeout_s: float,
        metrics: LLMMetrics,
        environ: Mapping[str, str] | None = None,
        tasks: TaskRouting | None = None,
    ) -> None:
        self._store = store
        self._tasks = tasks
        self._registry = registry
        self._control = control
        self._timeout_s = timeout_s
        self._metrics = metrics
        self._environ = os.environ if environ is None else environ
        self._sources: tuple[CustomSource, ...] = ()

    async def load(self) -> None:
        """Apply the stored sources (at startup)."""
        self._apply(await self._store.list())

    async def upsert(self, source: CustomSource) -> None:
        await self._store.upsert(source)
        others = [s for s in self._sources if s.name != source.name]
        self._apply([*others, source])
        logger.info("llm_source_saved", name=source.name, base_url=source.base_url, models=list(source.models))

    async def delete(self, name: str) -> None:
        if name not in {s.name for s in self._sources}:
            raise SourceNotFoundError(f"no source named {name!r}")
        if (await self._control.get_state()).backend == name:
            raise SourceInUseError(f"{name!r} is the active source; switch to another before deleting it")
        jobs = self._tasks.tasks_using(name) if self._tasks is not None else []
        if jobs:
            raise SourceInUseError(f"{name!r} is picked for {', '.join(jobs)}; switch those jobs before deleting it")
        await self._store.delete(name)
        self._apply([s for s in self._sources if s.name != name])
        logger.info("llm_source_deleted", name=name)

    @property
    def tasks(self) -> TaskRouting | None:
        return self._tasks

    def source(self, name: str) -> CustomSource | None:
        """An added source's definition (never its key), or None for a built-in backend."""
        return next((s for s in self._sources if s.name == name), None)

    def view(self) -> list[dict[str, Any]]:
        """What the dashboard shows: never the key, only where it is read from."""
        return [
            {
                "name": s.name,
                "base_url": s.base_url,
                "models": list(s.models),
                "structured_output": s.structured_output,
                "key_env": key_env_name(s.name),
                "key_set": bool(source_api_key(s.name, environ=self._environ)),
            }
            for s in self._sources
        ]

    def _apply(self, sources: list[CustomSource]) -> None:
        ordered = tuple(sorted(sources, key=lambda s: s.name))
        specs = {
            s.name: BackendSpec(
                name=s.name,
                client=build_source_client(s, timeout_s=self._timeout_s, metrics=self._metrics, environ=self._environ),
                default_model=s.models[0],
                allowed_models=s.models,
            )
            for s in ordered
        }
        self._registry.replace_custom(specs)
        self._control.update_backends(self._registry.models_by_backend(), self._registry.default_models())
        self._sources = ordered
