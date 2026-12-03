"""add user avatar columns

Revision ID: b47d9c2e5a10
Revises: e5f2a1b3c4d6
Create Date: 2026-12-03 15:20:00.000000

个人资料页要给「人」配头像，存储方式与 Agent 头像一致：
文件进 StorageBackend，库里只存 key / 内容类型 / SHA-256 / 更新时间。

注意这里**不复用 agents 的列**：头像属于「人」，同一个人换一把密钥登录
应该看到同一张脸，而 Agent 头像属于 Agent，两者生命周期不同。
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "b47d9c2e5a10"
down_revision = "e5f2a1b3c4d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("avatar_key", sa.String(length=300), nullable=True))
        batch_op.add_column(
            sa.Column("avatar_content_type", sa.String(length=40), nullable=True)
        )
        batch_op.add_column(sa.Column("avatar_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("avatar_updated_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("avatar_updated_at")
        batch_op.drop_column("avatar_sha256")
        batch_op.drop_column("avatar_content_type")
        batch_op.drop_column("avatar_key")
