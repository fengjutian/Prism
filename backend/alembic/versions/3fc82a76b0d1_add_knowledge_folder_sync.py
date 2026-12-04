"""Track knowledge documents managed by a local folder sync."""

import sqlalchemy as sa
from alembic import op

revision = "3fc82a76b0d1"
down_revision = "c70fd15ebd92"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("knowledge_documents", sa.Column("sync_source_key", sa.String(64), nullable=True))
    op.add_column("knowledge_documents", sa.Column("sync_relative_path", sa.String(1024), nullable=True))
    op.add_column("knowledge_documents", sa.Column("sync_digest", sa.String(64), nullable=False, server_default=""))
    op.create_index("ix_knowledge_documents_sync_source_key", "knowledge_documents", ["sync_source_key"])


def downgrade():
    op.drop_index("ix_knowledge_documents_sync_source_key", table_name="knowledge_documents")
    op.drop_column("knowledge_documents", "sync_digest")
    op.drop_column("knowledge_documents", "sync_relative_path")
    op.drop_column("knowledge_documents", "sync_source_key")
