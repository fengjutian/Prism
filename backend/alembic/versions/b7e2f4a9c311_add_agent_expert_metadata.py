"""add agent expert metadata

- `agents` 增加 `welcome_message`（欢迎语）与 `quick_prompts`（快捷提示）两列。
  两者都是**界面呈现**用的元数据，由模板创建 Agent 时带进来。
  刻意**不进 AgentVersion 快照**：回滚配置不该把用户后来改过的呈现层一起带走。

Revision ID: b7e2f4a9c311
Revises: d9f2a7c41e60
Create Date: 2026-12-02 21:45:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "b7e2f4a9c311"
down_revision = "d9f2a7c41e60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("welcome_message", sa.Text(), nullable=True))
    op.add_column(
        "agents",
        sa.Column("quick_prompts", sa.JSON(), nullable=True, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("agents", "quick_prompts")
    op.drop_column("agents", "welcome_message")
