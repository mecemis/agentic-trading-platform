"""Async database session management."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""

    pass


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def init_db(database_url: str, echo: bool = False) -> None:
    """Initialize the async database engine and session factory.

    ``pool_pre_ping=True`` issues a cheap "is this connection still
    alive?" check (a SELECT 1, or asyncpg's protocol-level equivalent)
    before checking out a pooled connection. Without it, a Postgres
    outage + recovery leaves the pool full of stale connections that
    raise on first use; the application keeps failing for the lifetime
    of those connections (or until it crashes and gets restarted).
    With pre-ping, dead connections are evicted on checkout and a
    fresh one opened in their place — Postgres recovery becomes
    transparent without a service restart.

    Without pre-ping, a Postgres restart leaves a pool of dead
    connections that only a service restart would clear.
    """
    global _engine, _session_factory
    _engine = create_async_engine(
        database_url,
        echo=echo,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
    )
    _session_factory = async_sessionmaker(_engine, class_=AsyncSession, expire_on_commit=False)


async def close_db() -> None:
    """Dispose the database engine."""
    global _engine
    if _engine:
        await _engine.dispose()
        _engine = None


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session with automatic rollback on error."""
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    async with _session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_engine() -> AsyncEngine | None:
    """Return the current engine (for migrations, health checks)."""
    return _engine
