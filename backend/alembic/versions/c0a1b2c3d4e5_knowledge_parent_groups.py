"""Group knowledge chunks by parent passage."""

import sqlalchemy as sa

from alembic import op

revision = "c0a1b2c3d4e5"
down_revision = "a97f31bd128c"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "knowledge_chunk_groups",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column(
            "knowledge_base_id",
            sa.String(36),
            sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "document_id",
            sa.String(36),
            sa.ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("section", sa.String(500), nullable=False, server_default=""),
        sa.Column("reason", sa.String(20), nullable=False, server_default="document"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "document_id", "seq", name="uq_knowledge_chunk_groups_doc_seq"),
    )
    op.add_column("knowledge_chunks", sa.Column("parent_seq", sa.Integer(), nullable=True))
    op.add_column(
        "knowledge_chunks",
        sa.Column("overlap_chars", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_knowledge_chunks_parent",
        "knowledge_chunks",
        ["document_id", "parent_seq"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_knowledge_chunks_parent", table_name="knowledge_chunks")
    op.drop_column("knowledge_chunks", "overlap_chars")
    op.drop_column("knowledge_chunks", "parent_seq")
    op.drop_table("knowledge_chunk_groups")
