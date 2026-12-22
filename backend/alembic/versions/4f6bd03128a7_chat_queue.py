"""Durable conversation outbox."""

import sqlalchemy as sa

from alembic import op

revision = "4f6bd03128a7"
down_revision = "f31c71a0ca84"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_outbox",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(160), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("running", sa.String(36), nullable=False),
        sa.Column("paused", sa.Boolean(), nullable=False),
        sa.Column("notice", sa.String(240), nullable=False),
    )


def downgrade():
    op.drop_table("chat_outbox")
