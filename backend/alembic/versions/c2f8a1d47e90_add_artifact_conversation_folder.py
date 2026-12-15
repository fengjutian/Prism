"""add artifact conversation folder

Revision ID: c2f8a1d47e90
Revises: b1e7c4a92d30
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c2f8a1d47e90"
down_revision: str | None = "b1e7c4a92d30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 不回填：历史文件仍位于 <tenant>/<invocation>/，NULL 是旧布局标记。
    op.add_column("tool_artifacts", sa.Column("conversation_id", sa.String(length=36), nullable=True))
    op.create_index("ix_tool_artifacts_conversation_id", "tool_artifacts", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_tool_artifacts_conversation_id", table_name="tool_artifacts")
    op.drop_column("tool_artifacts", "conversation_id")
