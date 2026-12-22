"""Manual closes of paper positions, requested from the dashboard.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-22

``strategy_runner.manual_closes`` holds one row per close an operator asked
for: the intent id (fixed by strategy, symbol and the 1m bar it was priced
at) is the primary key, so a repeated request inserts nothing and sends
nothing. Kept apart from ``decisions``, whose (strategy, bar) key belongs to
the strategy's own decision on that bar.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE strategy_runner.manual_closes (
        intent_id     text        PRIMARY KEY,
        strategy_id   text        NOT NULL,
        symbol        text        NOT NULL,
        bar_open_time timestamptz NOT NULL,
        direction     text        NOT NULL CHECK (direction IN ('close_long', 'close_short')),
        quantity      numeric     NOT NULL CHECK (quantity > 0),
        actor         text        NOT NULL,
        verdict       text,
        detail        text,
        created_at    timestamptz NOT NULL DEFAULT now(),
        finished_at   timestamptz
    )
    """,
    "CREATE INDEX manual_closes_strategy_idx ON strategy_runner.manual_closes (strategy_id, created_at DESC)",
)


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS strategy_runner.manual_closes"))
