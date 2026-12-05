"""Track replacement jobs independently of the published document index."""

import sqlalchemy as sa

from alembic import op

revision = "e3db41d986c2"
down_revision = "d6cf5bbaf821"


def upgrade():
    op.add_column(
        "knowledge_documents", sa.Column("update_status", sa.String(20), nullable=False, server_default=""),
    )
    op.add_column("knowledge_documents", sa.Column("update_error", sa.Text(), nullable=False, server_default=sa.text("('')")))


def downgrade():
    op.drop_column("knowledge_documents", "update_error")
    op.drop_column("knowledge_documents", "update_status")
