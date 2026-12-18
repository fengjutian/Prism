"""Add connector instances (user-authorized third-party MCP connections).

See docs/features/integrations/connectors.md.
"""

import sqlalchemy as sa

from alembic import op

revision = "b3f92a1c7d54"
down_revision = "c7e1a9b4d2f0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "connector_instances",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False, server_default="personal"),
        sa.Column("owner_user_id", sa.String(36), nullable=True),
        sa.Column("created_by", sa.String(36), nullable=False, server_default=""),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("auth_kind", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="connected"),
        # MySQL 不允许 TEXT 列带字面量默认值（报 1101），只能用表达式默认值。
        sa.Column("credentials_ct", sa.Text(), nullable=False, server_default=sa.text("('')")),

        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_connector_instances_tenant_name"),
    )
    op.create_index("ix_connector_instances_tenant_id", "connector_instances", ["tenant_id"])
    op.create_index(
        "ix_connector_instances_owner_user_id", "connector_instances", ["owner_user_id"]
    )


def downgrade():
    op.drop_index("ix_connector_instances_owner_user_id", table_name="connector_instances")
    op.drop_index("ix_connector_instances_tenant_id", table_name="connector_instances")
    op.drop_table("connector_instances")
