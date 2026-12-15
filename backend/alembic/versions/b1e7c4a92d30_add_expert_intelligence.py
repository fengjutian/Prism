"""add expert intelligence performance events

Revision ID: b1e7c4a92d30
Revises: a6e9c2f1b430
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b1e7c4a92d30"
down_revision: str | None = "a6e9c2f1b430"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "expert_performance_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("agent_id", sa.String(length=36), nullable=False),
        sa.Column("reviewer_agent_id", sa.String(length=36), nullable=True),
        sa.Column("run_id", sa.String(length=40), nullable=False),
        sa.Column("task_risk", sa.String(length=16), nullable=False),
        sa.Column("quality_score", sa.Integer(), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("retried", sa.Boolean(), nullable=False),
        sa.Column("reviewed", sa.Boolean(), nullable=False),
        sa.Column("expert_runs", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("failure_codes", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "run_id", name="uq_expert_performance_tenant_run"),
    )
    op.create_index("ix_expert_performance_events_tenant_id", "expert_performance_events", ["tenant_id"])
    op.create_index("ix_expert_performance_events_agent_id", "expert_performance_events", ["agent_id"])
    op.create_index("ix_expert_performance_events_reviewer_agent_id", "expert_performance_events", ["reviewer_agent_id"])
    op.create_index("ix_expert_performance_events_run_id", "expert_performance_events", ["run_id"])
    op.create_index("ix_expert_performance_events_created_at", "expert_performance_events", ["created_at"])
    op.create_index(
        "ix_expert_performance_tenant_agent_created",
        "expert_performance_events",
        ["tenant_id", "agent_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_expert_performance_tenant_agent_created", table_name="expert_performance_events")
    op.drop_index("ix_expert_performance_events_created_at", table_name="expert_performance_events")
    op.drop_index("ix_expert_performance_events_run_id", table_name="expert_performance_events")
    op.drop_index("ix_expert_performance_events_reviewer_agent_id", table_name="expert_performance_events")
    op.drop_index("ix_expert_performance_events_agent_id", table_name="expert_performance_events")
    op.drop_index("ix_expert_performance_events_tenant_id", table_name="expert_performance_events")
    op.drop_table("expert_performance_events")
