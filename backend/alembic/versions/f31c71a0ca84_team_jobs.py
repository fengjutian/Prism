"""Team queue and operation receipts."""

import sqlalchemy as sa

from alembic import op

revision = "f31c71a0ca84"
down_revision = "ce87472ade02"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "team_jobs",
        sa.Column(
            "session_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("tenant_id", sa.String(36), index=True, nullable=False),
        sa.Column("run_id", sa.String(40), unique=True, nullable=False),
        sa.Column("team_id", sa.String(36), nullable=False),
        sa.Column("key_id", sa.String(200), nullable=False),
        sa.Column("user_id", sa.String(200), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("status", sa.String(24), index=True, nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "tool_receipts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(36), index=True, nullable=False),
        sa.Column("run_id", sa.String(40), index=True, nullable=False),
        sa.Column("resource", sa.String(64), nullable=False),
        sa.Column("invocation_id", sa.String(64), nullable=False),
    )


def downgrade():
    op.drop_table("tool_receipts")
    op.drop_table("team_jobs")
