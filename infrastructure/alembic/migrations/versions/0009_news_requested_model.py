"""The model an operator picked for one queued article analysis.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-24

The article window queues an analysis and a background worker runs it later,
so a one-off model choice has to ride on the queued row, next to the one-off
``backend`` it belongs to. NULL leaves the model to the ``news_analysis`` job's
pick or the backend's default. The cap matches ``model_id``, the column the
answering model is written to.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE news.ai_analyses ADD COLUMN requested_model character varying(64)"))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE news.ai_analyses DROP COLUMN IF EXISTS requested_model"))
