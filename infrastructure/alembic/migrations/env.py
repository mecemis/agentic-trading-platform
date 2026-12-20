"""Alembic migration environment configuration.

Uses async PostgreSQL driver (asyncpg) and supports per-schema migrations.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import MutableMapping
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

# Alembic Config object
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Allow CI / production deployments to override the connection URL from the
# environment without rewriting alembic.ini. Falls back to whatever is in
# alembic.ini for local dev.
_db_url_override = os.environ.get("PLATFORM_DATABASE_URL")
if _db_url_override:
    config.set_main_option("sqlalchemy.url", _db_url_override)

# Import all models here so Alembic can detect them for autogenerate.
# As services define their SQLAlchemy models, add imports here.
# Example: from apps.portfolio_state_svc.models import Base as PortfolioBase
target_metadata = None  # Will be set when models are defined


# PostgreSQL schemas used by the platform:
SCHEMAS = [
    "audit",
    "backtest",
    "evaluation",
    "market_data",
    "narrative",
    "news",
    "portfolio",
    "research",
    "strategies",
    "trading",
]


def include_name(name: str | None, type_: str, parent_names: MutableMapping[Any, str | None]) -> bool:
    """Filter objects to include in autogenerate."""
    if type_ == "schema":
        return name in SCHEMAS
    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (generates SQL script)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        include_name=include_name,
        version_table_schema="public",
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations with the given connection."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema="public",
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in async mode with asyncpg."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
