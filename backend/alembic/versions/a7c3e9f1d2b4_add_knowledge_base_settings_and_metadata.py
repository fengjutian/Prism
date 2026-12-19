"""add knowledge base settings, document tags and chunk section

Revision ID: a7c3e9f1d2b4
Revises: f2b4d6e8a1c3
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7c3e9f1d2b4"
down_revision: str | None = "f2b4d6e8a1c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("knowledge_bases", sa.Column("chunk_size", sa.Integer(), nullable=True))
    op.add_column("knowledge_bases", sa.Column("chunk_overlap", sa.Integer(), nullable=True))
    op.add_column("knowledge_bases", sa.Column("keep_originals", sa.Boolean(), nullable=True))
    op.add_column(
        "knowledge_bases",
        sa.Column("auto_retrieve", sa.Boolean(), nullable=False, server_default="1"),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column("full_text_max_chars", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("tags", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("section", sa.String(length=500), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("knowledge_chunks", "section")
    op.drop_column("knowledge_documents", "tags")
    op.drop_column("knowledge_bases", "full_text_max_chars")
    op.drop_column("knowledge_bases", "auto_retrieve")
    op.drop_column("knowledge_bases", "keep_originals")
    op.drop_column("knowledge_bases", "chunk_overlap")
    op.drop_column("knowledge_bases", "chunk_size")
