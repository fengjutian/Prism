"""Private conversation canvas history."""

import sqlalchemy as sa

from alembic import op

revision = "5a04bc623dac"
down_revision = "02c81bf163ae"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "canvas_revisions",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(160), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("files", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("canvas_revisions")
