"""add proactive care policies, events and decisions

Revision ID: a3c9e1f5b7d2
Revises: f2b8e4a6c0d1
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a3c9e1f5b7d2"
down_revision: str | None = "f2b8e4a6c0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "proactive_policies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel_id", sa.String(36), sa.ForeignKey("channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("external_user_id", sa.String(120), nullable=False),
        sa.Column("message_template", sa.Text(), nullable=False),
        sa.Column("conditions", sa.JSON(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column("delivery_mode", sa.String(16), nullable=False, server_default="review"),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("quiet_start", sa.String(5), nullable=False, server_default="22:00"),
        sa.Column("quiet_end", sa.String(5), nullable=False, server_default="08:00"),
        sa.Column("min_interval_minutes", sa.Integer(), nullable=False, server_default="240"),
        sa.Column("daily_limit", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("dedupe_window_minutes", sa.Integer(), nullable=False, server_default="1440"),
        # 必须写 sa.false()（渲染成 DEFAULT false），不能写 sa.text("0")：
        # 后者渲染成 DEFAULT 0，是**整数**字面量，PostgreSQL 严格类型系统直接
        # 拒绝（boolean 列的默认值必须是 boolean 表达式）。SQLite 宽松所以
        # 本地测不出来，真 PG 一升级就炸。
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "agent_id", "name", name="uq_proactive_policies_agent_name"),
    )
    op.create_index("ix_proactive_policies_tenant_id", "proactive_policies", ["tenant_id"])
    op.create_index("ix_proactive_policies_agent_id", "proactive_policies", ["agent_id"])
    op.create_index("ix_proactive_policies_channel_id", "proactive_policies", ["channel_id"])
    op.create_index("ix_proactive_policies_event_type", "proactive_policies", ["event_type"])

    op.create_table(
        "proactive_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("event_key", sa.String(160), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("subject_user_id", sa.String(120), nullable=False, server_default=""),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "event_key", name="uq_proactive_events_key"),
    )
    op.create_index("ix_proactive_events_tenant_id", "proactive_events", ["tenant_id"])
    op.create_index("ix_proactive_events_event_type", "proactive_events", ["event_type"])
    op.create_index("ix_proactive_events_status", "proactive_events", ["status"])

    op.create_table(
        "proactive_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column(
            "policy_id", sa.String(36), sa.ForeignKey("proactive_policies.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "event_id", sa.String(36), sa.ForeignKey("proactive_events.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("dedupe_key", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("rendered_message", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("feedback", sa.String(20), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "policy_id", "dedupe_key", name="uq_proactive_decisions_dedupe"),
    )
    op.create_index("ix_proactive_decisions_tenant_id", "proactive_decisions", ["tenant_id"])
    op.create_index("ix_proactive_decisions_policy_id", "proactive_decisions", ["policy_id"])
    op.create_index("ix_proactive_decisions_event_id", "proactive_decisions", ["event_id"])
    op.create_index("ix_proactive_decisions_status", "proactive_decisions", ["status"])


def downgrade() -> None:
    op.drop_table("proactive_decisions")
    op.drop_table("proactive_events")
    op.drop_table("proactive_policies")
