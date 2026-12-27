"""Add structured network egress denial events."""

import sqlalchemy as sa

from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7ba"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "network_egress_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("audit_log_id", sa.String(length=36), nullable=True),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column("invocation_id", sa.String(length=36), nullable=True),
        sa.Column("agent_id", sa.String(length=36), nullable=True),
        sa.Column("tool_name", sa.String(length=120), nullable=True),
        sa.Column("job_id", sa.String(length=80), nullable=True),
        sa.Column("event_time", sa.String(length=64), nullable=True),
        sa.Column("protocol", sa.String(length=20), nullable=True),
        sa.Column("method", sa.String(length=20), nullable=True),
        sa.Column("host", sa.String(length=255), nullable=True),
        sa.Column("port", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_network_egress_events_tenant_id", "network_egress_events", ["tenant_id"])
    op.create_index("ix_network_egress_events_run_id", "network_egress_events", ["run_id"])
    op.create_index("ix_network_egress_events_tool_name", "network_egress_events", ["tool_name"])
    op.create_index("ix_network_egress_events_host", "network_egress_events", ["host"])
    op.create_index("ix_network_egress_events_created_at", "network_egress_events", ["created_at"])
    op.create_index(
        "ix_network_egress_events_tenant_created",
        "network_egress_events",
        ["tenant_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_network_egress_events_tenant_created", table_name="network_egress_events")
    op.drop_index("ix_network_egress_events_created_at", table_name="network_egress_events")
    op.drop_index("ix_network_egress_events_host", table_name="network_egress_events")
    op.drop_index("ix_network_egress_events_tool_name", table_name="network_egress_events")
    op.drop_index("ix_network_egress_events_run_id", table_name="network_egress_events")
    op.drop_index("ix_network_egress_events_tenant_id", table_name="network_egress_events")
    op.drop_table("network_egress_events")
