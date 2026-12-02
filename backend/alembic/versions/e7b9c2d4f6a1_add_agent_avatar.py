"""add agent avatar columns

Revision ID: e7b9c2d4f6a1
Revises: d4b6e8f1a2c3
Create Date: 2026-12-03 11:20:00.000000

头像文件存 StorageBackend，库里只存 key / 内容类型 / SHA-256 / 更新时间。
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "e7b9c2d4f6a1"
down_revision = "d4b6e8f1a2c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("avatar_key", sa.String(length=300), nullable=True))
        batch_op.add_column(
            sa.Column("avatar_content_type", sa.String(length=40), nullable=True)
        )
        batch_op.add_column(sa.Column("avatar_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("avatar_updated_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_column("avatar_updated_at")
        batch_op.drop_column("avatar_sha256")
        batch_op.drop_column("avatar_content_type")
        batch_op.drop_column("avatar_key")
