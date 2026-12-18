"""add knowledge graph aliases

Revision ID: c4d8e2f6a1b3
Revises: a9c1e3f5b7d2
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4d8e2f6a1b3"
down_revision: str | None = "a9c1e3f5b7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledge_graph_aliases",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("alias_key", sa.String(length=255), nullable=False),
        sa.Column("alias_name", sa.String(length=255), nullable=False),
        sa.Column("canonical_key", sa.String(length=255), nullable=False),
        sa.Column("canonical_name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "alias_key",
            name="uq_knowledge_graph_aliases_key",
        ),
    )
    with op.batch_alter_table("knowledge_graph_aliases", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_aliases_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )


def downgrade() -> None:
    op.drop_table("knowledge_graph_aliases")
