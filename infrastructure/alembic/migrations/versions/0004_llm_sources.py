"""LLM sources an operator adds from the dashboard.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21

``research.llm_sources`` holds one OpenAI-compatible API per row: its name,
base URL, the models it may serve and how structured output is requested. No
key is stored: a source's key is read from the environment variable
``LLM_KEY_<NAME>`` (see ``platform_llm.custom_sources``). The checks repeat the
service's validation so a hand-written row cannot smuggle in a CLI or a URL
with credentials.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_CREATE = """
CREATE TABLE research.llm_sources (
    name              text        PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9-]{1,31}$'),
    base_url          text        NOT NULL CHECK (base_url ~ '^https?://[^/@?#]+(/[^?#]*)?$'),
    models            jsonb       NOT NULL CHECK (jsonb_typeof(models) = 'array' AND jsonb_array_length(models) > 0),
    structured_output text        NOT NULL DEFAULT 'json_schema'
                                  CHECK (structured_output IN ('json_schema', 'prompt')),
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
)
"""


def upgrade() -> None:
    op.execute(sa.text(_CREATE))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS research.llm_sources"))
