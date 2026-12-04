"""Store the PDF page number on knowledge chunks."""

import sqlalchemy as sa
from alembic import op

revision = "a84c6522f9de"
down_revision = "e3db41d986c2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("knowledge_chunks", sa.Column("page_number", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("knowledge_chunks", "page_number")
