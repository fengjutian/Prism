"""Tenant evaluation suites and background jobs."""

import sqlalchemy as sa

from alembic import op

revision = "da3f27d881bf"
down_revision = "8e91b712ad35"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "evaluation_suites",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "evaluation_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("suite_id", sa.String(36), sa.ForeignKey("evaluation_suites.id"), nullable=False),
        sa.Column("agent_id", sa.String(36), nullable=False),
        sa.Column("key_id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("threshold", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("schedule", sa.String(120)),
        sa.Column("plan_id", sa.String(36), index=True),
        sa.Column("next_at", sa.DateTime(timezone=True), index=True),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("evaluation_jobs")
    op.drop_table("evaluation_suites")
