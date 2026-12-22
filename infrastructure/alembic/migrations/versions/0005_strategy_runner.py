"""The paper strategy runner's decisions and open barriers.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22

``strategy_runner.decisions`` holds one row per (strategy, closed bar): what
the runner decided and, for an intent, the risk verdict. The primary key is
the runner's idempotency point; a second tick on the same bar inserts nothing.
``strategy_runner.barriers`` holds the stop and target of a position the
runner opened, which the paper book does not keep.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_STATEMENTS = (
    "CREATE SCHEMA IF NOT EXISTS strategy_runner",
    """
    CREATE TABLE strategy_runner.decisions (
        strategy_id   text        NOT NULL,
        bar_open_time timestamptz NOT NULL,
        action        text        NOT NULL CHECK (action IN ('open', 'close', 'hold')),
        direction     text        CHECK (direction IN ('long', 'short', 'close_long', 'close_short')),
        reason        text        NOT NULL,
        intent_id     text,
        verdict       text,
        detail        text,
        created_at    timestamptz NOT NULL DEFAULT now(),
        finished_at   timestamptz,
        PRIMARY KEY (strategy_id, bar_open_time)
    )
    """,
    "CREATE INDEX decisions_recent_idx ON strategy_runner.decisions (bar_open_time DESC)",
    """
    CREATE TABLE strategy_runner.barriers (
        strategy_id text        PRIMARY KEY,
        side        text        NOT NULL CHECK (side IN ('long', 'short')),
        stop_loss   numeric,
        take_profit numeric,
        updated_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
)


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.execute(sa.text("DROP SCHEMA IF EXISTS strategy_runner CASCADE"))
