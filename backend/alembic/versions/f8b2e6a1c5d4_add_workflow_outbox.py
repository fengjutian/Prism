"""add workflow transactional outbox

Revision ID: f8b2e6a1c5d4
Revises: e7a1d5f0b4c3
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f8b2e6a1c5d4"
down_revision: str | None = "e7a1d5f0b4c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_outbox_events",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("execution_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(80), nullable=True),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_executions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("execution_id", "node_id", "event_type", "status", "tenant_id"):
        op.create_index(f"ix_workflow_outbox_events_{column}", "workflow_outbox_events", [column])


def downgrade() -> None:
    for column in ("tenant_id", "status", "event_type", "node_id", "execution_id"):
        op.drop_index(f"ix_workflow_outbox_events_{column}", table_name="workflow_outbox_events")
    op.drop_table("workflow_outbox_events")
