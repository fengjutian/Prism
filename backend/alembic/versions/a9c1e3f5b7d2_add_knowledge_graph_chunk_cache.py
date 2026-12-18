"""add knowledge graph chunk cache

Revision ID: a9c1e3f5b7d2
Revises: f3b1d7c9e2a4
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9c1e3f5b7d2"
down_revision: str | None = "f3b1d7c9e2a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledge_graph_chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "model",
            "digest",
            name="uq_knowledge_graph_chunks_digest",
        ),
    )
    with op.batch_alter_table("knowledge_graph_chunks", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_chunks_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_chunks_digest"), ["digest"], unique=False
        )


def downgrade() -> None:
    op.drop_table("knowledge_graph_chunks")
