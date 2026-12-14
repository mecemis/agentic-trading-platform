"""Enable pgvector for the advisor's dense retrieval.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-14

Only the extension: the retrieval tables arrive with the corpus index (M1 of
docs/design/ai-engineering-advisor.md), where the embedding model and its
dimension are recorded so a model change forces a re-index. The TimescaleDB
image used locally and in CI ships the extension; this makes it available in
the database.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))


def downgrade() -> None:
    # RESTRICT (the default): refuses while any column still uses the type.
    op.execute(sa.text("DROP EXTENSION IF EXISTS vector"))
