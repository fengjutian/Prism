"""add preferences table

个人偏好（语言、主题、界面密度……）按「租户 + 身份」存。

为什么带 tenant_id：仓库有条结构性不变量——除 `Tenant` 外所有表都必须继承
`TenantScoped`，否则 ORM 的租户过滤管不到它（`tests/identity/test_tenancy_orm.py`）。
`owner_key` 与 `Principal.key_id` 对齐：API Key 模式下是密钥 id，
OIDC 模式下是 `oidc:<sub>`。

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
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("owner_key", sa.String(length=200), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False, server_default=sa.text("('null')")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "owner_key", "key"),
    )
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_preferences_tenant_id"), ["tenant_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_preferences_tenant_id"))
    op.drop_table("preferences")
