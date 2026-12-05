"""Memory facts move to the prism_memory library; keep product fields in a side table."""

import sqlalchemy as sa
from alembic import op

revision = "9b2e4c71d3a8"
down_revision = "e6b2c7d41f05"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "memory_annotations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("agent_id", sa.String(36), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("sensitivity", sa.String(2), nullable=False, server_default="L1"),
        sa.Column("source_conversation_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_annotations_agent_id", "memory_annotations", ["agent_id"])
    op.create_index("ix_memory_annotations_created_at", "memory_annotations", ["created_at"])
    op.create_index("ix_memory_annotations_tenant_id", "memory_annotations", ["tenant_id"])


def downgrade():
    op.drop_index("ix_memory_annotations_tenant_id", table_name="memory_annotations")
    op.drop_index("ix_memory_annotations_created_at", table_name="memory_annotations")
    op.drop_index("ix_memory_annotations_agent_id", table_name="memory_annotations")
    op.drop_table("memory_annotations")
