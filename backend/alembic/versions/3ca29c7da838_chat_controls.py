"""Conversation preferences and immutable run settings."""

import sqlalchemy as sa

from alembic import op

revision = "3ca29c7da838"
down_revision = "5a04bc623dac"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("conversations", "runs"):
        op.add_column(table, sa.Column("chat_controls", sa.JSON(), nullable=True))


def downgrade():
    for table in ("runs", "conversations"):
        op.drop_column(table, "chat_controls")

