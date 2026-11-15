"""Baseline schema for every service in the platform.

Revision ID: 0001
Revises:
Create Date: 2026-11-23

The DDL lives next to this file in ``0001_baseline.sql`` (tables, indexes,
constraints, audit triggers, TimescaleDB hypertables and policies). Statements
are separated by a line holding only ``;;`` so dollar-quoted function bodies
need no SQL parser.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_SQL_FILE = Path(__file__).with_suffix(".sql")
_SCHEMAS = (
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
)


def _statements() -> list[str]:
    lines = _SQL_FILE.read_text(encoding="utf-8").splitlines()
    body = "\n".join(line for line in lines if not line.startswith("-- Baseline"))
    return [s.strip() for s in body.split("\n;;\n") if s.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(sa.text(statement))


def downgrade() -> None:
    for schema in reversed(_SCHEMAS):
        op.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
