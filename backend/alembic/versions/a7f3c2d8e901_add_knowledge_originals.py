"""Keep the uploaded original next to the extracted text.

Knowledge documents only stored parsed text, so the original was deleted right
after indexing and a re-parse was impossible. ``KNOWLEDGE_KEEP_ORIGINALS``
turns retention on; the columns stay empty when it is off (default).

See ``docs/features/knowledge/knowledge-originals.md``.
"""

import sqlalchemy as sa
from alembic import op

revision = "a7f3c2d8e901"
down_revision = "c3a7e1f9b204"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("knowledge_documents") as batch:
        batch.add_column(sa.Column("original_key", sa.String(1024), nullable=False, server_default=""))
        batch.add_column(sa.Column("original_name", sa.String(200), nullable=False, server_default=""))
        batch.add_column(sa.Column("original_size", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("original_sha256", sa.String(64), nullable=False, server_default=""))


def downgrade():
    with op.batch_alter_table("knowledge_documents") as batch:
        batch.drop_column("original_sha256")
        batch.drop_column("original_size")
        batch.drop_column("original_name")
        batch.drop_column("original_key")
