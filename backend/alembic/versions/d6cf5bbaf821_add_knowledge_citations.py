"""Persist conversation knowledge references."""

from alembic import op
import sqlalchemy as sa

revision = "d6cf5bbaf821"
down_revision = "a61c4c765b20"


def upgrade():
    op.add_column("messages", sa.Column("citations", sa.JSON(), nullable=False, server_default=sa.text("('[]')")))
    op.add_column("runs", sa.Column("knowledge_citations", sa.JSON(), nullable=False, server_default=sa.text("('[]')")))


def downgrade():
    op.drop_column("runs", "knowledge_citations")
    op.drop_column("messages", "citations")
