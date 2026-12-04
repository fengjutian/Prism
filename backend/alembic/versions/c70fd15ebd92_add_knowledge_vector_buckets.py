"""Add approximate vector candidates and backfill semantic embeddings."""

import sqlalchemy as sa
from alembic import op

from app.services.knowledge_base.vector_buckets import vector_bucket_keys

revision = "c70fd15ebd92"
down_revision = "5d12fae47b83"
branch_labels = None
depends_on = None


def upgrade():
    buckets = op.create_table(
        "knowledge_chunk_vector_buckets",
        sa.Column("chunk_id", sa.String(36), sa.ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("bucket", sa.Integer(), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
    )
    op.create_index("ix_knowledge_chunk_vector_buckets_lookup", buckets.name, ["tenant_id", "knowledge_base_id", "bucket"])
    op.create_index("ix_knowledge_chunk_vector_buckets_tenant_id", buckets.name, ["tenant_id"])
    if op.get_context().as_sql:
        # 离线（`--sql`）模式只渲染 DDL；桶回填需要在真实连接上读 embedding。
        return
    connection = op.get_bind()
    chunks = sa.table(
        "knowledge_chunks", sa.column("id"), sa.column("embedding", sa.JSON()),
        sa.column("tenant_id"), sa.column("knowledge_base_id"),
    )
    bases = sa.table("knowledge_bases", sa.column("id"), sa.column("embedding_model"), sa.column("tenant_id"))
    statement = sa.select(chunks).join(
        bases, sa.and_(chunks.c.knowledge_base_id == bases.c.id, chunks.c.tenant_id == bases.c.tenant_id)
    ).where(sa.or_(
        bases.c.embedding_model.startswith("remote:"), bases.c.embedding_model.startswith("onnx:")
    )).order_by(chunks.c.id).limit(100)
    cursor = ""
    while True:
        page = connection.execute(statement.where(chunks.c.id > cursor)).all()
        if not page:
            break
        rows = [
            {"chunk_id": row.id, "bucket": bucket, "knowledge_base_id": row.knowledge_base_id, "tenant_id": row.tenant_id}
            for row in page if isinstance(row.embedding, list)
            for bucket in vector_bucket_keys(row.embedding)
        ]
        if rows:
            connection.execute(buckets.insert(), rows)
        cursor = page[-1].id


def downgrade():
    op.drop_table("knowledge_chunk_vector_buckets")
