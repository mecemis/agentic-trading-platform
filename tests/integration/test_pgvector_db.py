"""Integration test: migration 0002 enables pgvector for the advisor's dense retrieval.

Proves the extension is installed by ``alembic upgrade head`` and that the
operations retrieval relies on work: a typed ``vector(n)`` value, the cosine
distance operator (``<=>``), and a dimension mismatch being rejected rather
than silently compared.

Run locally::

    make migrate
    uv run pytest -m integration tests/integration/test_pgvector_db.py
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.integration


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(database_url)
    yield eng
    await eng.dispose()


async def test_migration_installs_the_vector_extension(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        version = await conn.scalar(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))

    assert version is not None, "run `make migrate`: the vector extension is missing"


async def test_cosine_distance_orders_nearest_first(engine: AsyncEngine) -> None:
    # Arrange: a query vector and two candidates, one parallel and one orthogonal
    sql = text(
        """
        SELECT label
        FROM (VALUES ('parallel', '[2,0,0]'::vector(3)), ('orthogonal', '[0,1,0]'::vector(3))) AS c(label, v)
        ORDER BY v <=> '[1,0,0]'::vector(3)
        """
    )

    # Act
    async with engine.connect() as conn:
        labels = (await conn.scalars(sql)).all()

    # Assert: cosine ignores magnitude, so the parallel vector is at distance 0
    assert labels == ["parallel", "orthogonal"]


async def test_a_dimension_mismatch_is_an_error(engine: AsyncEngine) -> None:
    # A changed embedding model must fail loudly, never compare across dimensions.
    async with engine.connect() as conn:
        with pytest.raises(DBAPIError, match="different vector dimensions"):
            await conn.scalar(text("SELECT '[1,0,0]'::vector <=> '[1,0]'::vector"))
