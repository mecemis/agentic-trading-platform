"""The AI source and model each AI job runs on.

Every job the platform hands to a model (background news labelling, each
analysis, strategy drafts, the advisor) may have its own pick in
``research.task_llm`` (migration 0008). A job without one follows the general
choice in ``research.control``. A one-off choice made in an analysis window
beats both.

Resolution order for a call, one rule shared by every job:

1. the backend asked for in the request, when it is offered;
2. else the job's own pick, when its backend is still offered;
3. else the general choice, else the registry default.

The model is the request's when that backend serves it, else the job's pick
when the chosen backend is the job's, else the general model when it is the
general one, else the backend's default. A model name never crosses to
a backend that does not serve it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from platform_llm.base import LLMClient
from platform_llm.registry import LLMBackendRegistry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.control import BackendNotAllowedError, ModelNotAllowedError, ResearchControl
from platform_observability import get_logger

logger = get_logger(__name__)

#: Stable, dashboard-facing job names; the migration's CHECK repeats them.
TASKS: tuple[str, ...] = (
    "classify",
    "news_analysis",
    "news_synthesis",
    "market_analysis",
    "narrative_analysis",
    "squeeze_analysis",
    "strategy_draft",
    "advisor",
)

Resolver = Callable[..., Awaitable[tuple[LLMClient, str, str]]]


#: An analysis window's starting choices for one job; see ``TaskRouting.window``.
WindowSource = Callable[[], Awaitable[dict[str, Any]]]


class UnknownTaskError(LookupError):
    """No AI job by that name."""


@dataclass(frozen=True, slots=True)
class TaskChoice:
    backend: str
    model: str


class TaskStore(Protocol):
    async def list(self) -> dict[str, TaskChoice]: ...

    async def put(self, task: str, choice: TaskChoice) -> None: ...

    async def clear(self, task: str) -> None: ...


class InMemoryTaskStore:
    """Process-local store for tests and DB-less runs."""

    def __init__(self, choices: dict[str, TaskChoice] | None = None) -> None:
        self._choices = dict(choices or {})

    async def list(self) -> dict[str, TaskChoice]:
        return dict(self._choices)

    async def put(self, task: str, choice: TaskChoice) -> None:
        self._choices = {**self._choices, task: choice}

    async def clear(self, task: str) -> None:
        self._choices = {k: v for k, v in self._choices.items() if k != task}


class PostgresTaskStore:
    """``research.task_llm``: one row per job that has its own pick."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list(self) -> dict[str, TaskChoice]:
        async with self._session_factory() as session:
            rows = (await session.execute(text("SELECT task, backend, model FROM research.task_llm"))).mappings()
            return {row["task"]: TaskChoice(backend=row["backend"], model=row["model"]) for row in rows}

    async def put(self, task: str, choice: TaskChoice) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO research.task_llm (task, backend, model)
                    VALUES (:task, :backend, :model)
                    ON CONFLICT (task) DO UPDATE
                    SET backend = :backend, model = :model, updated_at = now()
                    """
                ),
                {"task": task, "backend": choice.backend, "model": choice.model},
            )
            await session.commit()

    async def clear(self, task: str) -> None:
        async with self._session_factory() as session:
            await session.execute(text("DELETE FROM research.task_llm WHERE task = :task"), {"task": task})
            await session.commit()


class TaskRouting:
    """Per-job picks over the backend registry, with the general control as fallback."""

    def __init__(self, *, registry: LLMBackendRegistry, control: ResearchControl, store: TaskStore) -> None:
        self._registry = registry
        self._control = control
        self._store = store
        self._choices: dict[str, TaskChoice] = {}

    async def load(self) -> None:
        """Adopt the stored picks (at startup). Stale ones fall back when resolved."""
        self._choices = {task: choice for task, choice in (await self._store.list()).items() if task in TASKS}
        logger.info("task_llm_loaded", picks={t: c.backend for t, c in self._choices.items()})

    def choice(self, task: str) -> TaskChoice | None:
        _require_task(task)
        return self._choices.get(task)

    def tasks_using(self, backend: str) -> list[str]:
        return [task for task in TASKS if (c := self._choices.get(task)) is not None and c.backend == backend]

    async def set(self, task: str, *, backend: str | None, model: str | None) -> None:
        """Give ``task`` its own pick, or clear it with ``backend=None``.

        A pick without a model takes the backend's default. Both are checked
        against what the registry offers right now.
        """
        _require_task(task)
        if backend is None:
            await self._store.clear(task)
            self._choices = {k: v for k, v in self._choices.items() if k != task}
            logger.info("task_llm_cleared", task=task)
            return
        if backend not in self._registry.available():
            raise BackendNotAllowedError(f"backend {backend!r} not available; available: {self._registry.available()}")
        spec = self._registry.spec(backend)
        chosen = model or spec.default_model
        if chosen not in spec.allowed_models:
            raise ModelNotAllowedError(f"model {chosen!r} not in {backend!r} allow-list {list(spec.allowed_models)}")
        choice = TaskChoice(backend=backend, model=chosen)
        await self._store.put(task, choice)
        self._choices = {**self._choices, task: choice}
        logger.info("task_llm_set", task=task, backend=backend, model=chosen)

    def resolver(self, task: str) -> Resolver:
        """The ``resolve_backend`` callable a job's analyzer or worker is built with."""
        _require_task(task)

        async def resolve(
            requested: str | None = None, requested_model: str | None = None
        ) -> tuple[LLMClient, str, str]:
            return await self._resolve(task, requested, requested_model)

        return resolve

    async def effective(self, task: str) -> tuple[str, str]:
        """(backend, model) a call for ``task`` with no one-off choice runs on now."""
        _, model, backend = await self._resolve(task, None, None)
        return backend, model

    async def window(self, task: str) -> dict[str, Any]:
        """What an analysis window's source and model lists start from for ``task``.

        ``default`` / ``default_model`` are what the job runs on when the window
        sends no one-off choice, so the window shows what will actually run.
        """
        _require_task(task)
        backend, model = await self.effective(task)
        return {
            "backends": list(self._registry.available()),
            "models": self._registry.models_by_backend(),
            "default": backend,
            "default_model": model,
        }

    def window_source(self, task: str) -> WindowSource:
        """``window`` bound to ``task``, for a feature's ``/backends`` endpoint."""
        _require_task(task)

        async def source() -> dict[str, Any]:
            return await self.window(task)

        return source

    async def view(self) -> list[dict[str, Any]]:
        rows = []
        for task in TASKS:
            choice = self._choices.get(task)
            backend, model = await self.effective(task)
            rows.append(
                {
                    "task": task,
                    "backend": choice.backend if choice else None,
                    "model": choice.model if choice else None,
                    "effective_backend": backend,
                    "effective_model": model,
                }
            )
        return rows

    async def _resolve(
        self, task: str, requested: str | None, requested_model: str | None
    ) -> tuple[LLMClient, str, str]:
        available = self._registry.available()
        state = await self._control.get_state()
        choice = self._choices.get(task)
        if requested in available:
            backend = requested
        elif choice is not None and choice.backend in available:
            backend = choice.backend
        elif state.backend in available:
            backend = state.backend
        else:
            backend = self._registry.default_backend
        allowed = self._registry.spec(backend).allowed_models
        if requested_model and requested == backend and requested_model in allowed:
            model: str | None = requested_model
        elif choice is not None and choice.backend == backend:
            model = choice.model
        elif backend == state.backend:
            model = state.model
        else:
            model = None
        return self._registry.resolve(backend, model)


def _require_task(task: str) -> None:
    if task not in TASKS:
        raise UnknownTaskError(f"no AI job named {task!r}; jobs: {list(TASKS)}")


def routing_for(routing: TaskRouting | None, registry: LLMBackendRegistry, control: ResearchControl) -> TaskRouting:
    """The service's routing, or one with no picks (every job on the general choice)."""
    return routing or TaskRouting(registry=registry, control=control, store=InMemoryTaskStore())


async def backends_view(
    window: WindowSource | None,
    *,
    allowed: Sequence[str],
    default: str,
    available: bool,
    models: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """The body of a feature's ``/backends`` endpoint.

    With a job behind it, the window starts from that job's pick. Without one
    (no LLM backend wired) it reports the static list it was built with.
    """
    if window is not None:
        base = await window()
    else:
        base = {"backends": list(allowed), "models": models or {}, "default": default, "default_model": None}
    return {**base, "available": available}
