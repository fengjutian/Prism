"""Store relative knowledge document folders."""

import sqlalchemy as sa
from alembic import op

revision = "f81b03d297ca"
down_revision = "d1b70ac264e8"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("knowledge_documents", sa.Column("folder_path", sa.String(1024), nullable=False, server_default=""))


def downgrade():
    op.drop_column("knowledge_documents", "folder_path")
