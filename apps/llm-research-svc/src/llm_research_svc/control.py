"""Runtime control (on/off + backend + model) for the research service.

Backed by the singleton ``research.control`` row (migrations 0030 + 0039) so a
dashboard toggle / backend switch / model switch persists across restarts.
State is cached in-process and read by the cycle loop and the news analysis
worker each tick; ``set_state`` updates the cache + DB together.

Pause semantics: ``enabled=False`` makes the cycle loop skip ingest/classify
entirely (zero LLM calls) — the process stays up and ``/status`` still responds.

Backend/model coupling: every backend carries its own model allow-list, so a
backend switch without an explicit model resets the model to that backend's
default instead of carrying over a model the new backend cannot serve.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_observability import get_logger

logger = get_logger(__name__)


class ModelNotAllowedError(ValueError):
    """Raised when a requested model is not in the active backend's allow-list."""


class BackendNotAllowedError(ValueError):
    """Raised when a requested backend is not available in this environment."""


@dataclass(frozen=True, slots=True)
class ControlState:
    enabled: bool
    model: str
    backend: str


class ResearchControl:
    """DB-backed on/off + backend + model switch with an in-process cache."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        default_enabled: bool,
        default_model: str,
        allowed_models: list[str],
        default_backend: str = "ollama",
        models_by_backend: dict[str, list[str]] | None = None,
        default_models: dict[str, str] | None = None,
    ) -> None:
        self._session_factory = session_factory
        # Per-backend allow-lists; the legacy single list backs the default backend.
        self._models_by_backend = (
            {k: list(v) for k, v in models_by_backend.items()}
            if models_by_backend
            else {default_backend: list(allowed_models)}
        )
        self._default_models = dict(default_models) if default_models else {default_backend: default_model}
        self._state = ControlState(enabled=default_enabled, model=default_model, backend=default_backend)

    @property
    def allowed_models(self) -> list[str]:
        """Allow-list of the ACTIVE backend (dashboard model picker)."""
        return list(self._models_by_backend.get(self._state.backend, []))

    @property
    def allowed_backends(self) -> list[str]:
        return list(self._models_by_backend)

    @property
    def models_by_backend(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self._models_by_backend.items()}

    @property
    def default_models(self) -> dict[str, str]:
        return dict(self._default_models)

    def update_backends(self, models_by_backend: dict[str, list[str]], default_models: dict[str, str]) -> None:
        """Adopt a new backend set after the operator adds, edits or deletes a source.

        The active backend must still be offered (deleting it is refused
        upstream). If its allow-list no longer holds the active model, the
        model falls back to the backend's default in the cache; the stored row
        is corrected the next time the state is set, and ``load`` applies the
        same fallback on a restart.
        """
        if self._state.backend not in models_by_backend:
            raise BackendNotAllowedError(f"backend {self._state.backend!r} is in use and cannot be removed")
        self._models_by_backend = {k: list(v) for k, v in models_by_backend.items()}
        self._default_models = dict(default_models)
        if self._state.model not in self._models_by_backend[self._state.backend]:
            fallback = self._default_models.get(self._state.backend, self._state.model)
            logger.warning("research_control_model_reset", backend=self._state.backend, model=fallback)
            self._state = ControlState(enabled=self._state.enabled, model=fallback, backend=self._state.backend)

    def _validate_backend(self, backend: str) -> None:
        if backend not in self._models_by_backend:
            raise BackendNotAllowedError(
                f"backend {backend!r} not available; available: {list(self._models_by_backend)}"
            )

    def _validate_model(self, model: str, *, backend: str | None = None) -> None:
        target = backend or self._state.backend
        allowed = self._models_by_backend.get(target, [])
        if model not in allowed:
            raise ModelNotAllowedError(f"model {model!r} not in {target!r} allow-list {allowed}")

    async def load(self) -> ControlState:
        """Hydrate the cache from the DB; seed the row from defaults if absent."""
        async with self._session_factory() as session:
            row = (
                await session.execute(text("SELECT enabled, model, backend FROM research.control WHERE id = 1"))
            ).first()
            if row is None:
                await session.execute(
                    text(
                        "INSERT INTO research.control (id, enabled, model, backend) "
                        "VALUES (1, :enabled, :model, :backend)"
                    ),
                    {"enabled": self._state.enabled, "model": self._state.model, "backend": self._state.backend},
                )
                await session.commit()
            else:
                backend = str(row.backend) if row.backend else self._state.backend
                model = str(row.model)
                if backend not in self._models_by_backend:
                    # Stored backend no longer constructible (key removed, CLI
                    # uninstalled) — fall back to the env default, loudly.
                    logger.warning("research_control_backend_unavailable", stored=backend)
                    backend = self._state.backend
                if model not in self._models_by_backend.get(backend, []):
                    model = self._default_models.get(backend, model)
                self._state = ControlState(enabled=bool(row.enabled), model=model, backend=backend)
        logger.info(
            "research_control_loaded",
            enabled=self._state.enabled,
            model=self._state.model,
            backend=self._state.backend,
        )
        return self._state

    async def get_state(self) -> ControlState:
        return self._state

    async def set_state(
        self,
        *,
        enabled: bool | None = None,
        model: str | None = None,
        backend: str | None = None,
    ) -> ControlState:
        """Update on/off, backend and/or model, persisting to the DB.

        A backend switch without an explicit model resets the model to the new
        backend's default. Model choices are validated against the (possibly
        new) backend's allow-list.
        """
        new_enabled = self._state.enabled if enabled is None else enabled
        new_backend = self._state.backend if backend is None else backend
        if backend is not None:
            self._validate_backend(new_backend)

        if model is not None:
            new_model = model
        elif backend is not None and new_backend != self._state.backend:
            new_model = self._default_models.get(new_backend, self._state.model)
        else:
            new_model = self._state.model
        if model is not None or new_backend != self._state.backend:
            self._validate_model(new_model, backend=new_backend)

        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO research.control (id, enabled, model, backend, updated_at)
                    VALUES (1, :enabled, :model, :backend, now())
                    ON CONFLICT (id) DO UPDATE
                    SET enabled = :enabled, model = :model, backend = :backend, updated_at = now()
                    """
                ),
                {"enabled": new_enabled, "model": new_model, "backend": new_backend},
            )
            await session.commit()
        self._state = ControlState(enabled=new_enabled, model=new_model, backend=new_backend)
        logger.info("research_control_updated", enabled=new_enabled, model=new_model, backend=new_backend)
        return self._state
