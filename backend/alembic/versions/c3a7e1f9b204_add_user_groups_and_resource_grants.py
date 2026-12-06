"""用户组与按组资源共享。

三张表：`user_groups`（组）、`user_group_members`（组员，指向 users.id）、
`resource_grants`（资源 → 组 的授权）。

授权是**加法**：没有这条记录时判定逻辑与之前完全一致；因此默认关闭的开关
并不需要——不建组、不授权就等于没有这个能力。

Revision ID: c3a7e1f9b204
Revises: e2b7c4d9f1a3
Create Date: 2026-12-06 12:40:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "c3a7e1f9b204"
down_revision = "e2b7c4d9f1a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_groups",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_user_groups_tenant_name"),
    )
    with op.batch_alter_table("user_groups", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_user_groups_tenant_id"), ["tenant_id"], unique=False)

    op.create_table(
        "user_group_members",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("group_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "user_id", name="uq_user_group_members"),
    )
    with op.batch_alter_table("user_group_members", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_user_group_members_group_id"), ["group_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_user_group_members_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_user_group_members_tenant_id"), ["tenant_id"], unique=False)

    op.create_table(
        "resource_grants",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.String(length=36), nullable=False),
        sa.Column("group_id", sa.String(length=36), nullable=False),
        sa.Column("permission", sa.String(length=16), nullable=False, server_default="read"),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "resource_type",
            "resource_id",
            "group_id",
            name="uq_resource_grants_target",
        ),
    )
    with op.batch_alter_table("resource_grants", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_resource_grants_resource_id"), ["resource_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_resource_grants_group_id"), ["group_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_resource_grants_tenant_id"), ["tenant_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("resource_grants", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_resource_grants_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_resource_grants_group_id"))
        batch_op.drop_index(batch_op.f("ix_resource_grants_resource_id"))
    op.drop_table("resource_grants")

    with op.batch_alter_table("user_group_members", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_user_group_members_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_user_group_members_user_id"))
        batch_op.drop_index(batch_op.f("ix_user_group_members_group_id"))
    op.drop_table("user_group_members")

    with op.batch_alter_table("user_groups", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_user_groups_tenant_id"))
    op.drop_table("user_groups")
