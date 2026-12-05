"""conversation 增加会话级模型覆盖与知识库绑定

- `conversations.model`：空表示跟随 Agent；非空只影响这一个会话。
- `conversations.knowledge_base_ids`：会话绑定的知识库 id 列表，每轮检索后注入上下文。

Revision ID: a7c3e9f2b815
Revises: f1a2b3c4d5e6
Create Date: 2026-12-03 17:40:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "a7c3e9f2b815"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("model", sa.String(length=120), nullable=True))
    # 已有会话统一落成空列表，读取侧不用再判断 NULL。
    op.add_column(
        "conversations",
        sa.Column(
            "knowledge_base_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("('[]')"),
        ),
    )


def downgrade() -> None:
    op.drop_column("conversations", "knowledge_base_ids")
    op.drop_column("conversations", "model")
