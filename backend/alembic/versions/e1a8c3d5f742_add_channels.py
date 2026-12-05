"""add channels and channel events

多渠道网关（钉钉 / 企业微信 / 微信公众号）：

- `channels`：一个渠道实例的配置（kind / 加密后的 config_json / enabled）；
- `channel_events`：入站事件去重与投递状态。

`config_json` 是 Text 而不是 JSON：敏感字段是 AES-GCM 密文，仍然用 JSON 文本
承载，避免某些数据库驱动对 JSON 列的字符串转义差异。

Revision ID: e1a8c3d5f742
Revises: c3f7a1e9d204
Create Date: 2026-12-03 10:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "e1a8c3d5f742"
down_revision = "c3f7a1e9d204"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "channels",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("agent_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "agent_id", "name", name="uq_channels_agent_name"),
    )
    with op.batch_alter_table("channels", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_channels_tenant_id"), ["tenant_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_channels_agent_id"), ["agent_id"], unique=False)

    op.create_table(
        "channel_events",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("channel_id", sa.String(length=36), nullable=False),
        sa.Column("event_id", sa.String(length=200), nullable=False),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="received"
        ),
        sa.Column("conversation_id", sa.String(length=36), nullable=True),
        sa.Column("run_id", sa.String(length=36), nullable=True),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["channel_id"], ["channels.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "channel_id", "event_id", name="uq_channel_events_event"
        ),
    )
    with op.batch_alter_table("channel_events", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_channel_events_tenant_id"), ["tenant_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_channel_events_channel_id"), ["channel_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_channel_events_status"), ["status"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("channel_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_channel_events_status"))
        batch_op.drop_index(batch_op.f("ix_channel_events_channel_id"))
        batch_op.drop_index(batch_op.f("ix_channel_events_tenant_id"))
    op.drop_table("channel_events")

    with op.batch_alter_table("channels", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_channels_agent_id"))
        batch_op.drop_index(batch_op.f("ix_channels_tenant_id"))
    op.drop_table("channels")
