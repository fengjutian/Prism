"""Credential-scoped team preferences and session projects."""

import sqlalchemy as sa

from alembic import op

revision = "b49270e912ab"
down_revision = "5a04bc623dac"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "team_profiles",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("team_id", sa.String(36), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("memory", sa.Text(), nullable=False),
        sa.Column("workspace", sa.String(16), nullable=False),
    )
    op.create_table(
        "team_projects",
        sa.Column(
            "session_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("owner", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("team_projects")
    op.drop_table("team_profiles")
