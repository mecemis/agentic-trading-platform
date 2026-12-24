"""A model picked in the article window is kept on the queued row (real Postgres, migration 0009).

Run with ``pytest -m integration``. Everything happens inside one outer
transaction that is rolled back: the store's commits only release savepoints,
so the live analysis worker never sees the temporary article or its queued
analysis and never spends a model call on it.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from llm_research_svc.news.store import PostgresNewsStore
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.integration


def _db_url() -> str:
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    )


@pytest.fixture()
async def maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(_db_url())
    async with engine.connect() as conn:
        outer = await conn.begin()
        yield async_sessionmaker(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint")
        await outer.rollback()
    await engine.dispose()


async def _article(maker: async_sessionmaker[AsyncSession]) -> str:
    article_id = str(uuid.uuid4())
    async with maker() as session:
        await session.execute(
            text(
                """
                INSERT INTO news.articles (article_id, dedup_key, canonical_url, title, source, published_at)
                VALUES (:id, :key, 'https://itest.invalid/a', 'itest article', 'itest', now())
                """
            ),
            {"id": article_id, "key": f"itest-{article_id}"},
        )
        await session.commit()
    return article_id


async def _requested_model(maker: async_sessionmaker[AsyncSession], analysis_id: object) -> object:
    async with maker() as session:
        row = await session.execute(
            text("SELECT requested_model FROM news.ai_analyses WHERE analysis_id = :id"), {"id": analysis_id}
        )
        return row.scalar_one()


async def test_the_queued_row_keeps_the_picked_model(maker: async_sessionmaker[AsyncSession]) -> None:
    article_id = await _article(maker)

    queued = await PostgresNewsStore(session_factory=maker).queue_analysis(
        article_id, requested_by="itest", backend="cli", model="opus"
    )

    assert queued is not None
    assert await _requested_model(maker, queued["analysis_id"]) == "opus"


async def test_a_row_without_a_pick_leaves_the_model_to_the_job(maker: async_sessionmaker[AsyncSession]) -> None:
    article_id = await _article(maker)

    queued = await PostgresNewsStore(session_factory=maker).queue_analysis(article_id, requested_by="itest")

    assert queued is not None
    assert await _requested_model(maker, queued["analysis_id"]) is None


async def test_the_table_refuses_an_overlong_model(maker: async_sessionmaker[AsyncSession]) -> None:
    article_id = await _article(maker)

    with pytest.raises(DBAPIError):
        await PostgresNewsStore(session_factory=maker).queue_analysis(article_id, requested_by="itest", model="m" * 65)
