"""harden workflow reliability and cancellation

Revision ID: a9c3e7b1d5f0
Revises: f8b2e6a1c5d4
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9c3e7b1d5f0"
down_revision: str | None = "f8b2e6a1c5d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_node_results", sa.Column("idempotency_key", sa.String(200), nullable=True))
    op.create_index(
        "uq_workflow_node_results_idempotency_key",
        "workflow_node_results",
        ["idempotency_key"],
        unique=True,
    )
    op.add_column("workflow_outbox_events", sa.Column("dead_lettered_at", sa.DateTime(timezone=True)))
    op.add_column("workflow_outbox_events", sa.Column("last_error", sa.Text()))
    op.create_table(
        "workflow_cancellation_requests",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("execution_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(80), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("external_job_id", sa.String(160)),
        sa.Column("reason", sa.Text()),
        sa.Column("last_error", sa.Text()),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_executions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_workflow_cancellation_tenant_idempotency",
        ),
    )
    for column in ("execution_id", "node_id", "status", "external_job_id", "tenant_id"):
        op.create_index(
            f"ix_workflow_cancellation_requests_{column}",
            "workflow_cancellation_requests",
            [column],
        )


def downgrade() -> None:
    for column in ("tenant_id", "external_job_id", "status", "node_id", "execution_id"):
        op.drop_index(
            f"ix_workflow_cancellation_requests_{column}",
            table_name="workflow_cancellation_requests",
        )
    op.drop_table("workflow_cancellation_requests")
    op.drop_column("workflow_outbox_events", "last_error")
    op.drop_column("workflow_outbox_events", "dead_lettered_at")
    op.drop_index("uq_workflow_node_results_idempotency_key", table_name="workflow_node_results")
    op.drop_column("workflow_node_results", "idempotency_key")
