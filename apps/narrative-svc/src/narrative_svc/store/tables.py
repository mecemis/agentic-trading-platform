"""SQLAlchemy Core table for the point-in-time store.

Query-building only — the table is created by Alembic migration 0024, not by
this metadata. Columns must stay in sync with that migration.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = sa.MetaData(schema="narrative")

observations = sa.Table(
    "observations",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column("source", sa.String(64), nullable=False),
    sa.Column("entity_type", sa.String(32), nullable=False),
    sa.Column("entity_id", sa.String(128), nullable=False),
    sa.Column("metric", sa.String(64), nullable=False),
    sa.Column("value", sa.Float, nullable=False),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("meta", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.UniqueConstraint(
        "source",
        "entity_type",
        "entity_id",
        "metric",
        "observed_at",
        name="uq_narrative_observations_natural_key",
    ),
)

# Natural-key columns, in order — the idempotency conflict target.
NATURAL_KEY = ["source", "entity_type", "entity_id", "metric", "observed_at"]

# Materialized dashboard snapshots (migration 0025). Each row is one rendered
# view (radar / opportunities / portfolios / narrative_tokens); the read API
# serves the latest per view_key instead of recomputing from observations.
dashboard_snapshots = sa.Table(
    "dashboard_snapshots",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column("view_key", sa.String(64), nullable=False),
    sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.UniqueConstraint("view_key", "generated_at", name="uq_narrative_dashboard_snapshots_view_time"),
)
