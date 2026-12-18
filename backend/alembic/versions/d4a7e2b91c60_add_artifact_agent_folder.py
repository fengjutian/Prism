"""add artifact agent folder

Revision ID: d4a7e2b91c60
Revises: c2f8a1d47e90
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4a7e2b91c60"
down_revision: str | None = "c2f8a1d47e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 不回填：历史文件仍按旧 key 读取，NULL 是旧布局标记。
    op.add_column("tool_artifacts", sa.Column("agent_id", sa.String(length=36), nullable=True))
    op.create_index("ix_tool_artifacts_agent_id", "tool_artifacts", ["agent_id"])


def downgrade() -> None:
    op.drop_index("ix_tool_artifacts_agent_id", table_name="tool_artifacts")
    op.drop_column("tool_artifacts", "agent_id")
