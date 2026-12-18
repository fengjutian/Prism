"""add graph community sensitivity and evidence

Revision ID: f2b4d6e8a1c3
Revises: e8f2a4c6b1d3
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2b4d6e8a1c3"
down_revision: str | None = "e8f2a4c6b1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "knowledge_graph_communities",
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
    )
    op.add_column(
        "knowledge_graph_communities",
        sa.Column("level", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "knowledge_graph_communities",
        sa.Column("parent_key", sa.String(length=64), nullable=False, server_default="global"),
    )
    op.add_column(
        "knowledge_graph_communities",
        sa.Column(
            "entity_keys",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("('[]')"),
        ),
    )
    op.add_column(
        "knowledge_graph_communities",
        sa.Column(
            "document_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("('[]')"),
        ),
    )
    op.add_column(
        "knowledge_graph_communities",
        sa.Column(
            "chunk_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("('[]')"),
        ),
    )
    op.add_column(
        "knowledge_graph_communities",
        sa.Column("input_digest", sa.String(length=64), nullable=False, server_default=""),
    )
    op.execute(
        "UPDATE knowledge_graph_communities SET level = CASE WHEN kind = 'global' THEN 0 ELSE 1 END, "
        "parent_key = CASE WHEN kind = 'global' THEN '' ELSE 'global' END"
    )


def downgrade() -> None:
    op.drop_column("knowledge_graph_communities", "input_digest")
    op.drop_column("knowledge_graph_communities", "chunk_ids")
    op.drop_column("knowledge_graph_communities", "document_ids")
    op.drop_column("knowledge_graph_communities", "entity_keys")
    op.drop_column("knowledge_graph_communities", "parent_key")
    op.drop_column("knowledge_graph_communities", "level")
    op.drop_column("knowledge_graph_communities", "sensitivity")
