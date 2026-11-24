"""Integration test: GET /api/v1/families/defaults/{family}.

Calls the route handler function directly (bypassing the ASGI lifespan so
platform_security / NATS are not required). Relies on the family_defaults
rows seeded by Task 1.3 (already in DB).

Each test re-initialises the DB engine so asyncpg connections are bound to
the correct event loop (pytest-asyncio creates a new loop per test by default).
"""

from __future__ import annotations

import os

import pytest

_DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get(
    "PLATFORM_DATABASE_URL",
    "postgresql+asyncpg://platform:platform@localhost:5432/platform",
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
async def db_per_test():
    """Re-init the async engine for every test to avoid cross-loop errors.

    Also seeds ``strategies.strategy_family_defaults`` from the canonical seed
    (idempotent ``upsert_all``). In production these rows are written at
    registry-svc startup (``main.py`` lifespan); the CI test job runs no service,
    so a fresh database would otherwise be empty and the route would raise
    ``NoResultFound`` on the ``_global_default`` lookup.
    """
    from strategy_registry_svc.family_defaults_seed import upsert_all

    from platform_config import close_db, get_session, init_db

    init_db(_DATABASE_URL)
    async with get_session() as session:
        await upsert_all(session)
    yield
    await close_db()


@pytest.mark.asyncio
async def test_get_known_family():
    from strategy_registry_svc.routes import get_family_defaults

    body = await get_family_defaults("tsmom")
    assert body["family"] == "tsmom"
    # Trail retired 2026-08-23 (migration 0060) — no multiplier beat no trail.
    assert body["exit_method"] == "signal_flip_with_safety"
    assert body["trail_atr_mult"] is None
    assert body["leverage_class_mod"] == 1.0
    assert body["time_stop_bars"] == 168


@pytest.mark.asyncio
async def test_unknown_family_returns_global_default():
    """Unknown family → should return the _global_default row, NOT 404.

    This is critical for future-promoted strategies in unknown families.
    """
    from strategy_registry_svc.routes import get_family_defaults

    body = await get_family_defaults("some_brand_new_family")
    assert body["family"] == "_global_default"
    assert body["exit_method"] == "fixed_sl_tp"
    assert body["leverage_class_mod"] == 0.5
