"""add semantic cache and guardrail policies

Revision ID: c1f4a9b7d2e5
Revises: e7b9c2d4f6a1
Create Date: 2026-12-03 11:30:00.000000

两张能力表 + Agent 的语义缓存开关：

* `semantic_cache_entries` 只存 prompt 哈希/向量与最终回答，按租户隔离；
* `guardrail_policies` / `guardrail_events` 存规则与命中元数据（不存原文）。
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "c1f4a9b7d2e5"
down_revision = "e7b9c2d4f6a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "semantic_cache_enabled",
                sa.Boolean(),
                nullable=False,
                server_default="0",
            )
        )

    op.create_table(
        "semantic_cache_entries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("agent_id", sa.String(length=36), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=False),
        sa.Column("response", sa.Text(), nullable=False),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_hit_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "agent_id",
            "config_hash",
            "prompt_hash",
            name="uq_semantic_cache_prompt",
        ),
    )
    op.create_index(
        "ix_semantic_cache_entries_tenant_id",
        "semantic_cache_entries",
        ["tenant_id"],
    )
    op.create_index(
        "ix_semantic_cache_entries_agent_id",
        "semantic_cache_entries",
        ["agent_id"],
    )
    op.create_index(
        "ix_semantic_cache_entries_prompt_hash",
        "semantic_cache_entries",
        ["prompt_hash"],
    )
    op.create_index(
        "ix_semantic_cache_entries_config_hash",
        "semantic_cache_entries",
        ["config_hash"],
    )
    op.create_index(
        "ix_semantic_cache_entries_created_at",
        "semantic_cache_entries",
        ["created_at"],
    )
    op.create_index(
        "ix_semantic_cache_entries_expires_at",
        "semantic_cache_entries",
        ["expires_at"],
    )

    op.create_table(
        "guardrail_policies",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("action", sa.String(length=10), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_guardrail_policy_name"),
    )
    op.create_index(
        "ix_guardrail_policies_tenant_id", "guardrail_policies", ["tenant_id"]
    )

    op.create_table(
        "guardrail_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("policy_id", sa.String(length=36), nullable=True),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("action", sa.String(length=10), nullable=False),
        sa.Column("rule", sa.String(length=80), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("content_chars", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_guardrail_events_tenant_id", "guardrail_events", ["tenant_id"])
    op.create_index("ix_guardrail_events_policy_id", "guardrail_events", ["policy_id"])
    op.create_index("ix_guardrail_events_run_id", "guardrail_events", ["run_id"])
    op.create_index("ix_guardrail_events_created_at", "guardrail_events", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_guardrail_events_created_at", table_name="guardrail_events")
    op.drop_index("ix_guardrail_events_run_id", table_name="guardrail_events")
    op.drop_index("ix_guardrail_events_policy_id", table_name="guardrail_events")
    op.drop_index("ix_guardrail_events_tenant_id", table_name="guardrail_events")
    op.drop_table("guardrail_events")

    op.drop_index("ix_guardrail_policies_tenant_id", table_name="guardrail_policies")
    op.drop_table("guardrail_policies")

    op.drop_index("ix_semantic_cache_entries_expires_at", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_created_at", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_config_hash", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_prompt_hash", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_agent_id", table_name="semantic_cache_entries")
    op.drop_index("ix_semantic_cache_entries_tenant_id", table_name="semantic_cache_entries")
    op.drop_table("semantic_cache_entries")

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_column("semantic_cache_enabled")
