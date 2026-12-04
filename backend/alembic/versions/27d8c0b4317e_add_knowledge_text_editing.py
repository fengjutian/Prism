"""Enable native text editing and store queued text updates."""

import sqlalchemy as sa
from alembic import op

revision = "27d8c0b4317e"
down_revision = "b720dfc2c61a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "knowledge_documents",
        sa.Column("editable_text", sa.Boolean(), nullable=False, server_default="0"),
    )
    op.add_column("index_jobs", sa.Column("pending_text", sa.Text(), nullable=True))
    op.execute(sa.text("""
        UPDATE knowledge_documents SET editable_text = true
        WHERE EXISTS (
            SELECT 1 FROM knowledge_bases
            WHERE knowledge_bases.id = knowledge_documents.knowledge_base_id
              AND NOT knowledge_bases.is_system
        )
        AND NOT EXISTS (
            SELECT 1 FROM index_jobs WHERE index_jobs.document_id = knowledge_documents.id
        )
    """))


def downgrade():
    op.drop_column("index_jobs", "pending_text")
    op.drop_column("knowledge_documents", "editable_text")
