"""add expert package market tables

- `expert_packages`：逻辑包
- `expert_package_versions`：版本 + manifest + 内容摘要 + 存储 key + 可选签名
- `expert_installations`：租户安装记录与它创建的资源快照

Revision ID: f1a2b3c4d5e6
Revises: b47d9c2e5a10
Create Date: 2026-12-03 15:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "f1a2b3c4d5e6"
down_revision = "b47d9c2e5a10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "expert_packages",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("author", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "name", name="uq_expert_packages_tenant_name"),
    )
    op.create_index("ix_expert_packages_tenant_id", "expert_packages", ["tenant_id"])
    op.create_index("ix_expert_packages_name", "expert_packages", ["name"])

    op.create_table(
        "expert_package_versions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("package_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_key", sa.String(length=300), nullable=False),
        sa.Column("signature", sa.String(length=128), nullable=True),
        sa.Column("signed", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_id"], ["expert_packages.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "package_id", "version", name="uq_expert_package_versions_pkg_version"
        ),
    )
    op.create_index(
        "ix_expert_package_versions_tenant_id", "expert_package_versions", ["tenant_id"]
    )
    op.create_index(
        "ix_expert_package_versions_package_id", "expert_package_versions", ["package_id"]
    )

    op.create_table(
        "expert_installations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("package_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("resources", sa.JSON(), nullable=False),
        sa.Column("installed_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_id"], ["expert_packages.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "tenant_id", "package_id", name="uq_expert_installations_tenant_package"
        ),
    )
    op.create_index(
        "ix_expert_installations_tenant_id", "expert_installations", ["tenant_id"]
    )
    op.create_index(
        "ix_expert_installations_package_id", "expert_installations", ["package_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_expert_installations_package_id", table_name="expert_installations")
    op.drop_index("ix_expert_installations_tenant_id", table_name="expert_installations")
    op.drop_table("expert_installations")
    op.drop_index(
        "ix_expert_package_versions_package_id", table_name="expert_package_versions"
    )
    op.drop_index(
        "ix_expert_package_versions_tenant_id", table_name="expert_package_versions"
    )
    op.drop_table("expert_package_versions")
    op.drop_index("ix_expert_packages_name", table_name="expert_packages")
    op.drop_index("ix_expert_packages_tenant_id", table_name="expert_packages")
    op.drop_table("expert_packages")
