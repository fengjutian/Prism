"""Persist conversation knowledge filters and their run snapshots."""

import sqlalchemy as sa
from alembic import op

revision = "d1b70ac264e8"
down_revision = "c2e7426d93ab"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("conversations", "runs"):
        op.add_column(table, sa.Column("knowledge_filters", sa.JSON(), nullable=False, server_default=sa.text("('{}')")))


def downgrade():
    for table in ("runs", "conversations"):
        op.drop_column(table, "knowledge_filters")
