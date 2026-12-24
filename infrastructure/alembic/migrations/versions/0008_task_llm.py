"""The AI source and model an operator picks for each AI job.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-24

``research.task_llm`` holds one row per job that has its own pick (news
labelling, each analysis, strategy drafts, the advisor). A job without a row
follows the general choice in ``research.control``. The backend is a name from
the research service's registry (a built-in backend or a row of
``research.llm_sources``); the model is checked against that backend's
allow-list by the service, which is the only writer.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

_CREATE = """
CREATE TABLE research.task_llm (
    task       text        PRIMARY KEY CHECK (task IN (
                               'classify', 'news_analysis', 'news_synthesis', 'market_analysis',
                               'narrative_analysis', 'squeeze_analysis', 'strategy_draft', 'advisor')),
    backend    text        NOT NULL CHECK (backend ~ '^[a-z][a-z0-9-]{1,31}$'),
    model      text        NOT NULL CHECK (length(model) BETWEEN 1 AND 200),
    updated_at timestamptz NOT NULL DEFAULT now()
)
"""


def upgrade() -> None:
    op.execute(sa.text(_CREATE))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS research.task_llm"))
