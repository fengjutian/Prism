"""Add category and source to knowledge documents."""

import sqlalchemy as sa
from alembic import op

revision = "c2e7426d93ab"
down_revision = "b64e341c82a1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("knowledge_documents", sa.Column("category", sa.String(120), nullable=False, server_default=""))
    op.add_column("knowledge_documents", sa.Column("source", sa.String(500), nullable=False, server_default=""))


def downgrade():
    op.drop_column("knowledge_documents", "source")
    op.drop_column("knowledge_documents", "category")
