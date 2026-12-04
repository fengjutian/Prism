"""Add portable full-text keyword postings and backfill existing chunks."""

from itertools import batched

import sqlalchemy as sa
from alembic import op

from app.services.knowledge_base.hybrid import indexed_terms

revision = "5d12fae47b83"
down_revision = "27d8c0b4317e"
branch_labels = None
depends_on = None


def upgrade():
    postings = op.create_table(
        "knowledge_chunk_terms",
        sa.Column("chunk_id", sa.String(36), sa.ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("term", sa.String(64), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
    )
    op.create_index("ix_knowledge_chunk_terms_lookup", "knowledge_chunk_terms", ["tenant_id", "knowledge_base_id", "term"])
    op.create_index("ix_knowledge_chunk_terms_tenant_id", "knowledge_chunk_terms", ["tenant_id"])
    context = op.get_context()
    if context.as_sql:
        # 离线（`--sql`）模式没有可查询的连接：这里只该产出 DDL。
        # 分词回填依赖 Python 侧 `indexed_terms`，留给在线迁移执行。
        return
    connection = op.get_bind()
    chunks = sa.table(
        "knowledge_chunks", sa.column("id"), sa.column("text"),
        sa.column("tenant_id"), sa.column("knowledge_base_id"),
    )
    cursor = ""
    while True:
        page = connection.execute(
            sa.select(chunks).where(chunks.c.id > cursor).order_by(chunks.c.id).limit(100)
        ).all()
        if not page:
            break
        records = (
            {"chunk_id": row.id, "term": term, "knowledge_base_id": row.knowledge_base_id, "tenant_id": row.tenant_id}
            for row in page for term in indexed_terms(row.text)
        )
        for batch in batched(records, 1000):
            connection.execute(postings.insert(), list(batch))
        cursor = page[-1].id


def downgrade():
    op.drop_table("knowledge_chunk_terms")
