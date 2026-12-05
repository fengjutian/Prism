"""Narrow credentials for the memory MCP endpoint."""

import sqlalchemy as sa
from alembic import op

revision = "c7e1a9b4d2f0"
down_revision = "d4b8e2f6a1c7"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "memory_tokens",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("read_only", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_tokens_token_hash", "memory_tokens", ["token_hash"], unique=True)
    op.create_index("ix_memory_tokens_tenant_id", "memory_tokens", ["tenant_id"])


def downgrade():
    op.drop_index("ix_memory_tokens_tenant_id", table_name="memory_tokens")
    op.drop_index("ix_memory_tokens_token_hash", table_name="memory_tokens")
    op.drop_table("memory_tokens")
