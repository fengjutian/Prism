"""merge workflow and gateway quota heads

两个并行开发的功能都从 `f5c18e3a7b90` 分叉，各写了一份迁移，于是出现两个 head。
这一版不做什么，只把两条链合并：`alembic upgrade head` 必须只有一条路可走。

Revision ID: d4f8a2c61b90
Revises: 9c1e4b7a2d30, c7d2e8b3a415
Create Date: 2026-12-02 11:11:59.144336
"""

from __future__ import annotations

revision = "d4f8a2c61b90"
down_revision = ("9c1e4b7a2d30", "c7d2e8b3a415")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
