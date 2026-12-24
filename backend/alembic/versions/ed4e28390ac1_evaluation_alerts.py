"""Evaluation rules and delivery history."""

import sqlalchemy as sa

from alembic import op

revision = "ed4e28390ac1"
down_revision = "da3f27d881bf"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "evaluation_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("suite_id", sa.String(36), nullable=False),
        sa.Column("agent_id", sa.String(36), nullable=False),
        sa.Column("threshold", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("webhook", sa.Boolean(), nullable=False),
        sa.Column("muted_until", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_id", "suite_id", "agent_id"),
    )
    op.create_table(
        "evaluation_alerts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("rule_id", sa.String(36), sa.ForeignKey("evaluation_rules.id"), nullable=False, index=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("delivery", sa.String(16), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("evaluation_alerts")
    op.drop_table("evaluation_rules")
