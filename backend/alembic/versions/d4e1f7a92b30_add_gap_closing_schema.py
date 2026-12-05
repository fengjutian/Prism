"""add gap-closing schema: versions, invitations, identities, runtime settings, catalogs

一次落完「半成品缺口补齐」批次需要的全部表与列（见
`docs/features/planning/gap-closing-plan.md` §7.1）。

**为什么只有一个迁移**：Alembic 的迁移链是**线性单链**，两个并行分支各写一个
迁移必然分叉（`down_revision` 指向同一个 head）。所以这张表集中落一次，
后面的功能实现只写服务层与接口层，不再碰迁移目录。

新增的表：

- `conversation_versions` —— 会话在某一时刻的消息快照（线程历史版本化）
- `membership_invitations` —— 加入租户的邀请（管理员不必事先知道对方的 IdP subject）
- `user_identities` —— 外部身份绑定（`User.subject` 是单值，一人只能有一个身份串）
- `oidc_providers` —— 可登录的 OIDC 身份源（`config.py` 只能配一个 issuer）
- `model_download_jobs` —— 本地模型下载任务（Ollama / ONNX 通用，任务持久化可续跑）
- `runtime_settings` —— 租户级运行时配置（加密落库、可热生效）
- `tool_catalogs` / `tool_catalog_items` —— 工具目录（按场景给工具打包）
- `backup_runs` —— 备份执行记录（失败要可见）

新增的列：

- `agents.persona_code` —— 当前 MBTI 人设代码（运行中切换人设）
- `agents.tool_names` —— Agent 绑定的工具名列表（工具目录应用后的结果）
- `knowledge_bases.is_system` —— 系统库标记（产物内容索引用的库不进用户列表）
- `users.email` —— 邮箱（邀请流程按邮箱匹配被邀人）

Revision ID: d4e1f7a92b30
Revises: c1f4a9b7d2e5
Create Date: 2026-12-03 13:40:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "d4e1f7a92b30"
down_revision = "c1f4a9b7d2e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- 列 ----
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("persona_code", sa.String(length=16), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "tool_names",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("('[]')"),
            )
        )

    with op.batch_alter_table("knowledge_bases", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "is_system",
                sa.Boolean(),
                nullable=False,
                server_default="0",
            )
        )

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("email", sa.String(length=320), nullable=True))
        batch_op.create_index("ix_users_email", ["email"])

    # ---- 表 ----
    op.create_table(
        "conversation_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "snapshot", sa.JSON(), nullable=False, server_default=sa.text("('[]')")
        ),
        sa.Column("message_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "summary_message_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "source", sa.String(length=16), nullable=False, server_default="auto"
        ),
        sa.Column("label", sa.String(length=120), nullable=True),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "conversation_id",
            "version",
            name="uq_conversation_versions_conversation_version",
        ),
    )
    op.create_index(
        "ix_conversation_versions_tenant_id", "conversation_versions", ["tenant_id"]
    )
    op.create_index(
        "ix_conversation_versions_conversation_id",
        "conversation_versions",
        ["conversation_id"],
    )
    op.create_index(
        "ix_conversation_versions_run_id", "conversation_versions", ["run_id"]
    )
    op.create_index(
        "ix_conversation_versions_created_at", "conversation_versions", ["created_at"]
    )

    op.create_table(
        "membership_invitations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column(
            "provider", sa.String(length=20), nullable=False, server_default="oidc"
        ),
        sa.Column(
            "role", sa.String(length=20), nullable=False, server_default="viewer"
        ),
        sa.Column("invited_by", sa.String(length=120), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "token_hash", name="uq_membership_invitations_tenant_token"
        ),
    )
    op.create_index(
        "ix_membership_invitations_tenant_id", "membership_invitations", ["tenant_id"]
    )
    op.create_index(
        "ix_membership_invitations_email", "membership_invitations", ["email"]
    )

    op.create_table(
        "user_identities",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("external_id", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider",
            "external_id",
            name="uq_user_identities_tenant_provider_subject",
        ),
    )
    op.create_index(
        "ix_user_identities_tenant_id", "user_identities", ["tenant_id"]
    )
    op.create_index("ix_user_identities_user_id", "user_identities", ["user_id"])

    op.create_table(
        "oidc_providers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("issuer", sa.String(length=300), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("client_secret", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column(
            "redirect_uri", sa.String(length=500), nullable=False, server_default=""
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_oidc_providers_tenant_id", "oidc_providers", ["tenant_id"])

    op.create_table(
        "model_download_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column(
            "kind", sa.String(length=20), nullable=False, server_default="ollama"
        ),
        sa.Column("model_name", sa.String(length=200), nullable=False),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="pending"
        ),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_model_download_jobs_tenant_id", "model_download_jobs", ["tenant_id"]
    )
    op.create_index(
        "ix_model_download_jobs_model_name", "model_download_jobs", ["model_name"]
    )
    op.create_index(
        "ix_model_download_jobs_status", "model_download_jobs", ["status"]
    )

    op.create_table(
        "runtime_settings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column(
            "value_type", sa.String(length=16), nullable=False, server_default="str"
        ),
        sa.Column("updated_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "key", name="uq_runtime_settings_tenant_key"
        ),
    )
    op.create_index("ix_runtime_settings_tenant_id", "runtime_settings", ["tenant_id"])
    op.create_index("ix_runtime_settings_key", "runtime_settings", ["key"])

    op.create_table(
        "tool_catalogs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "description", sa.Text(), nullable=False, server_default=sa.text("('')")
        ),
        sa.Column(
            "is_builtin", sa.Boolean(), nullable=False, server_default="0"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_tool_catalogs_tenant_id", "tool_catalogs", ["tenant_id"])

    op.create_table(
        "tool_catalog_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("catalog_id", sa.String(length=36), nullable=False),
        sa.Column("tool_name", sa.String(length=120), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["catalog_id"], ["tool_catalogs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "catalog_id", "tool_name", name="uq_tool_catalog_items_catalog_tool"
        ),
    )
    op.create_index(
        "ix_tool_catalog_items_tenant_id", "tool_catalog_items", ["tenant_id"]
    )
    op.create_index(
        "ix_tool_catalog_items_catalog_id", "tool_catalog_items", ["catalog_id"]
    )

    op.create_table(
        "backup_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column(
            "trigger", sa.String(length=16), nullable=False, server_default="manual"
        ),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="pending"
        ),
        sa.Column("storage_key", sa.String(length=500), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_backup_runs_tenant_id", "backup_runs", ["tenant_id"])
    op.create_index("ix_backup_runs_status", "backup_runs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_backup_runs_status", table_name="backup_runs")
    op.drop_index("ix_backup_runs_tenant_id", table_name="backup_runs")
    op.drop_table("backup_runs")

    op.drop_index("ix_tool_catalog_items_catalog_id", table_name="tool_catalog_items")
    op.drop_index("ix_tool_catalog_items_tenant_id", table_name="tool_catalog_items")
    op.drop_table("tool_catalog_items")

    op.drop_index("ix_tool_catalogs_tenant_id", table_name="tool_catalogs")
    op.drop_table("tool_catalogs")

    op.drop_index("ix_runtime_settings_key", table_name="runtime_settings")
    op.drop_index("ix_runtime_settings_tenant_id", table_name="runtime_settings")
    op.drop_table("runtime_settings")

    op.drop_index("ix_model_download_jobs_status", table_name="model_download_jobs")
    op.drop_index(
        "ix_model_download_jobs_model_name", table_name="model_download_jobs"
    )
    op.drop_index(
        "ix_model_download_jobs_tenant_id", table_name="model_download_jobs"
    )
    op.drop_table("model_download_jobs")

    op.drop_index("ix_oidc_providers_tenant_id", table_name="oidc_providers")
    op.drop_table("oidc_providers")

    op.drop_index("ix_user_identities_user_id", table_name="user_identities")
    op.drop_index("ix_user_identities_tenant_id", table_name="user_identities")
    op.drop_table("user_identities")

    op.drop_index(
        "ix_membership_invitations_email", table_name="membership_invitations"
    )
    op.drop_index(
        "ix_membership_invitations_tenant_id", table_name="membership_invitations"
    )
    op.drop_table("membership_invitations")

    op.drop_index(
        "ix_conversation_versions_created_at", table_name="conversation_versions"
    )
    op.drop_index("ix_conversation_versions_run_id", table_name="conversation_versions")
    op.drop_index(
        "ix_conversation_versions_conversation_id", table_name="conversation_versions"
    )
    op.drop_index(
        "ix_conversation_versions_tenant_id", table_name="conversation_versions"
    )
    op.drop_table("conversation_versions")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index("ix_users_email")
        batch_op.drop_column("email")

    with op.batch_alter_table("knowledge_bases", schema=None) as batch_op:
        batch_op.drop_column("is_system")

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_column("tool_names")
        batch_op.drop_column("persona_code")
