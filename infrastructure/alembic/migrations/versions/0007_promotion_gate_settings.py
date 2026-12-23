"""Gate thresholds an operator saves for each promotion step.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23

``strategies.promotion_gate_settings`` holds one row per step that has saved
values (``backtested`` or ``approved``); a step without a row uses the
built-in thresholds. promotion-svc is the only writer and reads the row on
every advance.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE strategies.promotion_gate_settings (
        stage       text        PRIMARY KEY CHECK (stage IN ('backtested', 'approved')),
        thresholds  jsonb       NOT NULL,
        updated_by  text        NOT NULL,
        updated_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
)


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS strategies.promotion_gate_settings"))
