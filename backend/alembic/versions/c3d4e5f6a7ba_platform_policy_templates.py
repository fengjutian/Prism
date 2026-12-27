"""Add platform-level guardrail policy templates, versions and tenant overrides."""

import sqlalchemy as sa

from alembic import op

revision = "c3d4e5f6a7ba"
down_revision = "c3d4e5f6a7b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guardrail_policy_templates",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("policies", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "guardrail_policy_template_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("policies", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("template_id", "version", name="uq_guardrail_template_version"),
    )
    op.create_index(
        "ix_guardrail_policy_template_versions_template_id",
        "guardrail_policy_template_versions",
        ["template_id"],
    )
    op.create_table(
        "guardrail_policy_template_overrides",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("policies", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "template_id", name="uq_guardrail_template_override"),
    )
    op.create_index(
        "ix_guardrail_policy_template_overrides_tenant_id",
        "guardrail_policy_template_overrides",
        ["tenant_id"],
    )
    op.create_index(
        "ix_guardrail_policy_template_overrides_template_id",
        "guardrail_policy_template_overrides",
        ["template_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_guardrail_policy_template_overrides_template_id",
        table_name="guardrail_policy_template_overrides",
    )
    op.drop_index(
        "ix_guardrail_policy_template_overrides_tenant_id",
        table_name="guardrail_policy_template_overrides",
    )
    op.drop_table("guardrail_policy_template_overrides")
    op.drop_index(
        "ix_guardrail_policy_template_versions_template_id",
        table_name="guardrail_policy_template_versions",
    )
    op.drop_table("guardrail_policy_template_versions")
    op.drop_table("guardrail_policy_templates")
