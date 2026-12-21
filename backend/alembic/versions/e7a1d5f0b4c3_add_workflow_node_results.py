"""add durable workflow node results

Revision ID: e7a1d5f0b4c3
Revises: d6f0c4e9a3b2
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7a1d5f0b4c3"
down_revision: str | None = "d6f0c4e9a3b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_node_results",
        sa.Column("execution_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(80), nullable=False),
        sa.Column("fence", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("port", sa.String(40), nullable=False),
        sa.Column("output", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_executions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("execution_id", "node_id"),
    )
    op.create_index("ix_workflow_node_results_tenant_id", "workflow_node_results", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_workflow_node_results_tenant_id", table_name="workflow_node_results")
    op.drop_table("workflow_node_results")
