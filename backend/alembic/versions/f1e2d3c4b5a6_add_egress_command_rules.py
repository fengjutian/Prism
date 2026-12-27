"""Add dynamic command-prefix egress rules."""

import sqlalchemy as sa

from alembic import op

revision = "f1e2d3c4b5a6"
down_revision = "b3c4d5e6f7a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "egress_command_rules",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("tool_name", sa.String(length=120), nullable=False),
        sa.Column("command_prefix", sa.String(length=512), nullable=False),
        sa.Column("allowlist", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "tool_name",
            "command_prefix",
            name="uq_egress_command_rules_scope",
        ),
    )
    op.create_index("ix_egress_command_rules_tenant_id", "egress_command_rules", ["tenant_id"])
    op.create_index(
        "ix_egress_command_rules_tenant_tool",
        "egress_command_rules",
        ["tenant_id", "tool_name"],
    )


def downgrade() -> None:
    op.drop_index("ix_egress_command_rules_tenant_tool", table_name="egress_command_rules")
    op.drop_index("ix_egress_command_rules_tenant_id", table_name="egress_command_rules")
    op.drop_table("egress_command_rules")
