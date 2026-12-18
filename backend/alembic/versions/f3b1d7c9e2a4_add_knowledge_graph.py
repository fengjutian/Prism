"""add knowledge graph

Revision ID: f3b1d7c9e2a4
Revises: e5b9c7d2a4f1
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3b1d7c9e2a4"
down_revision: str | None = "e5b9c7d2a4f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 说明：Text 列的默认值一律写成 `sa.text("('')")` 表达式形式。
    # MySQL 不允许 TEXT/BLOB/JSON 列带字面量默认值（报 1101
    # "BLOB, TEXT, GEOMETRY or JSON column can't have a default value"），
    # 字面量 `""` 只能在 SQLite / PostgreSQL 上跑通。8.0.13+ 的 MySQL
    # 支持表达式默认值，所以统一用这个写法，三种数据库行为一致。
    op.create_table(
        "knowledge_graph_documents",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["knowledge_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "knowledge_base_id", "document_id", name="uq_knowledge_graph_documents_doc"
        ),
    )
    with op.batch_alter_table("knowledge_graph_documents", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_documents_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_documents_document_id"),
            ["document_id"],
            unique=False,
        )

    op.create_table(
        "knowledge_graph_entities",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("name_key", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("type", sa.String(length=30), nullable=False, server_default="other"),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["chunk_id"], ["knowledge_chunks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["knowledge_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "document_id",
            "chunk_id",
            "name_key",
            name="uq_knowledge_graph_entities_mention",
        ),
    )
    with op.batch_alter_table("knowledge_graph_entities", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_entities_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_entities_document_id"),
            ["document_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_entities_chunk_id"), ["chunk_id"], unique=False
        )
        batch_op.create_index(
            "ix_knowledge_graph_entities_lookup",
            ["tenant_id", "knowledge_base_id", "name_key"],
            unique=False,
        )

    op.create_table(
        "knowledge_graph_relations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_key", sa.String(length=255), nullable=False),
        sa.Column("target_key", sa.String(length=255), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("strength", sa.Float(), nullable=False, server_default="5"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["chunk_id"], ["knowledge_chunks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["knowledge_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "document_id",
            "chunk_id",
            "source_key",
            "target_key",
            "label",
            name="uq_knowledge_graph_relations_mention",
        ),
    )
    with op.batch_alter_table("knowledge_graph_relations", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_relations_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_relations_document_id"),
            ["document_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_relations_chunk_id"), ["chunk_id"], unique=False
        )
        batch_op.create_index(
            "ix_knowledge_graph_relations_source",
            ["tenant_id", "knowledge_base_id", "source_key"],
            unique=False,
        )
        batch_op.create_index(
            "ix_knowledge_graph_relations_target",
            ["tenant_id", "knowledge_base_id", "target_key"],
            unique=False,
        )

    op.create_table(
        "knowledge_graph_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("total_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("knowledge_graph_jobs", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_knowledge_graph_jobs_knowledge_base_id"),
            ["knowledge_base_id"],
            unique=False,
        )
        batch_op.create_index(batch_op.f("ix_knowledge_graph_jobs_status"), ["status"], unique=False)


def downgrade() -> None:
    op.drop_table("knowledge_graph_jobs")
    op.drop_table("knowledge_graph_relations")
    op.drop_table("knowledge_graph_entities")
    op.drop_table("knowledge_graph_documents")
