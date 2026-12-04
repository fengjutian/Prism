"""Persist local file modification checkpoints."""

import sqlalchemy as sa

from alembic import op

revision = "a61c4c765b20"
down_revision = "d4e81c6a25b3"


def upgrade():
    op.add_column("tool_invocations", sa.Column("file_checkpoint", sa.JSON(), nullable=True))
    op.add_column("agents", sa.Column("mcp_enabled", sa.Boolean(), nullable=False, server_default="0"))
    op.add_column("agents", sa.Column("memory_policy", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("agents", "memory_policy")
    op.drop_column("agents", "mcp_enabled")
    op.drop_column("tool_invocations", "file_checkpoint")
