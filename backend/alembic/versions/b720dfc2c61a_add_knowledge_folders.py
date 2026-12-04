"""Persist explicitly created knowledge folders."""

import sqlalchemy as sa
from alembic import op

revision = "b720dfc2c61a"
down_revision = "f81b03d297ca"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "knowledge_folders",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(36), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.String(1024), nullable=False),
    )
    op.create_index("ix_knowledge_folders_tenant_id", "knowledge_folders", ["tenant_id"])
    op.create_index("ix_knowledge_folders_knowledge_base_id", "knowledge_folders", ["knowledge_base_id"])


def downgrade():
    op.drop_table("knowledge_folders")
