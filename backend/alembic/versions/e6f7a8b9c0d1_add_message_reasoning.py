"""Persist model reasoning alongside assistant messages."""

import sqlalchemy as sa

from alembic import op

revision = "e6f7a8b9c0d1"
down_revision = "f1e2d3c4b5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("reasoning", sa.Text(), nullable=False, server_default=sa.text("('')")),
    )


def downgrade() -> None:
    op.drop_column("messages", "reasoning")
