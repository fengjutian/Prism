"""Private conversation canvas workspaces."""

import sqlalchemy as sa

from alembic import op

revision = "02c81bf163ae"
down_revision = "d83ae42bd31a"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "canvas_workspaces",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(160), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("canvas_workspaces")
