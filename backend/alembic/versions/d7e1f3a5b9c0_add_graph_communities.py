"""add graph communities and job kind

Revision ID: d7e1f3a5b9c0
Revises: c4d8e2f6a1b3
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7e1f3a5b9c0"
down_revision: str | None = "c4d8e2f6a1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "knowledge_graph_jobs",
        sa.Column("kind", sa.String(length=20), nullable=False, server_default="graph"),
    )
    op.create_index(
        "ix_knowledge_graph_jobs_kind", "knowledge_graph_jobs", ["kind"], unique=False
    )
    op.create_table(
        "knowledge_graph_communities",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False, server_default="community"),
        sa.Column("community_key", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        # Text 列的默认值必须写成表达式形式：MySQL 不允许 TEXT 列带字面量默认值
        # （报 1101），详见 f3b1d7c9e2a4_add_knowledge_graph.py 里的同类说明。
        sa.Column("summary", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "kind",
            "community_key",
            name="uq_knowledge_graph_communities_key",
        ),
    )
    with op.batch_alter_table("knowledge_graph_communities", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_communities_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )


def downgrade() -> None:
    op.drop_table("knowledge_graph_communities")
    op.drop_index("ix_knowledge_graph_jobs_kind", table_name="knowledge_graph_jobs")
    op.drop_column("knowledge_graph_jobs", "kind")
