"""add preferences table

个人偏好（语言、主题、界面密度……）按**身份**存，不按租户存：偏好是「这个人」
的界面设置，同一个 OIDC subject 换租户时应该跟着人走。

`owner_key` 与 `Principal.key_id` 对齐：API Key 模式下是密钥 id，
OIDC 模式下是 `oidc:<sub>`。因此这张表**不**继承 TenantScoped——
读接口永远按当前身份过滤，不存在跨租户读到的可能。

Revision ID: c8e5b1d7a394
Revises: b2c7e1f4a830
Create Date: 2026-12-02 20:10:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "c8e5b1d7a394"
down_revision = "b2c7e1f4a830"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "preferences",
        sa.Column("owner_key", sa.String(length=200), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False, server_default=sa.text("'null'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("owner_key", "key"),
    )


def downgrade() -> None:
    op.drop_table("preferences")
