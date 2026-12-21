"""add durable workflow node claims

Revision ID: c5e9b3d8f2a1
Revises: b4d8a2c7e1f0
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5e9b3d8f2a1"
down_revision: str | None = "b4d8a2c7e1f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_node_claims",
        sa.Column("execution_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(80), nullable=False),
        sa.Column("owner", sa.String(160), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_executions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("execution_id", "node_id"),
    )
    op.create_index("ix_workflow_node_claims_owner", "workflow_node_claims", ["owner"])
    op.create_index(
        "ix_workflow_node_claims_lease_expires_at", "workflow_node_claims", ["lease_expires_at"]
    )
    op.create_index("ix_workflow_node_claims_tenant_id", "workflow_node_claims", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_workflow_node_claims_tenant_id", table_name="workflow_node_claims")
    op.drop_index("ix_workflow_node_claims_lease_expires_at", table_name="workflow_node_claims")
    op.drop_index("ix_workflow_node_claims_owner", table_name="workflow_node_claims")
    op.drop_table("workflow_node_claims")
