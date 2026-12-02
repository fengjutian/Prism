"""add skill package source and resource dir

技能包安装会把两件事记在技能行上：`package_source`（来自哪里，例如
"hub:<entry_id>"）与 `package_dir`（资源文件目录，相对 artifact 根目录）。
两者都默认为空串——手工创建或单文件导入的技能没有来源，也没有资源目录。

Revision ID: b2c7e1f4a830
Revises: d4f8a2c61b90
Create Date: 2026-12-02 14:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b2c7e1f4a830"
down_revision = "d4f8a2c61b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 已有行的库必须给默认值，否则 NOT NULL 加列会失败。
    with op.batch_alter_table("skills", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "package_source",
                sa.String(length=120),
                nullable=False,
                server_default=sa.text("''"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "package_dir",
                sa.String(length=400),
                nullable=False,
                server_default=sa.text("''"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("skills", schema=None) as batch_op:
        batch_op.drop_column("package_dir")
        batch_op.drop_column("package_source")
