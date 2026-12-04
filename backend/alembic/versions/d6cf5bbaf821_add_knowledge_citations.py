"""Persist conversation knowledge references."""

import sqlalchemy as sa
from alembic import op

revision = "d6cf5bbaf821"
down_revision = "a61c4c765b20"


def upgrade():
    op.add_column("messages", sa.Column("citations", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("runs", sa.Column("knowledge_citations", sa.JSON(), nullable=False, server_default="[]"))


def downgrade():
    op.drop_column("runs", "knowledge_citations")
    op.drop_column("messages", "citations")
