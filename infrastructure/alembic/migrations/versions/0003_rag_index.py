"""Retrieval index for the platform advisor.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14

``rag.indexes`` names one build of the index: corpus snapshot, chunking
strategy, embedding model and its dimension, and whether chunk headers were
indexed. A different model or chunking is a different index, never a silent
overwrite. ``rag.chunks`` holds the chunk text, its embedding and its lexemes.

The ``embedding`` column is an untyped ``vector`` because each index may use a
different model; ``platform_rag.store`` refuses vectors whose dimension does not
match the index. Search is an exact scan filtered by index: the corpus is a few
thousand chunks, so an approximate (HNSW/IVF) index would add recall loss for no
measurable latency gain. ``lexemes`` is built from the retrieval tokenizer's
output (identifiers kept whole and split), not from Postgres's own parser.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_STATEMENTS = (
    "CREATE SCHEMA IF NOT EXISTS rag",
    """
    CREATE TABLE rag.indexes (
        index_id        bigserial PRIMARY KEY,
        snapshot        text        NOT NULL,
        chunking        text        NOT NULL,
        embedding_model text        NOT NULL,
        dimensions      integer     NOT NULL CHECK (dimensions > 0),
        contextual      boolean     NOT NULL,
        created_at      timestamptz NOT NULL DEFAULT now(),
        UNIQUE (snapshot, chunking, embedding_model, contextual)
    )
    """,
    """
    CREATE TABLE rag.chunks (
        index_id   bigint   NOT NULL REFERENCES rag.indexes (index_id) ON DELETE CASCADE,
        chunk_id   text     NOT NULL,
        doc_ids    text[]   NOT NULL,
        kind       text     NOT NULL,
        path       text     NOT NULL,
        title      text     NOT NULL,
        header     text     NOT NULL,
        body       text     NOT NULL,
        start_line integer  NOT NULL,
        end_line   integer  NOT NULL,
        lexemes    tsvector NOT NULL,
        embedding  vector   NOT NULL,
        PRIMARY KEY (index_id, chunk_id)
    )
    """,
    "CREATE INDEX chunks_lexemes_gin ON rag.chunks USING gin (lexemes)",
)


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(sa.text(statement))


def downgrade() -> None:
    op.execute(sa.text("DROP SCHEMA IF EXISTS rag CASCADE"))
