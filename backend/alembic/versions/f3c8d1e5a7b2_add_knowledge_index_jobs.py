"""add knowledge index jobs

Revision ID: f3c8d1e5a7b2
Revises: c4e7a1b93d20
Create Date: 2026-12-02 09:40:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'f3c8d1e5a7b2'
down_revision = 'c4e7a1b93d20'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 文档的索引状态：pending（排队中）/ ready（可检索）/ failed（失败）。
    #
    # 「已入库」和「可检索」从此是两件事——文件上传走后台队列，
    # 上传成功不代表内容已经能检索到。
    with op.batch_alter_table('knowledge_documents', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'index_status',
                sa.String(length=20),
                server_default='pending',
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                'index_error',
                sa.Text(),
                server_default=sa.text("('')"),
                nullable=False,
            )
        )

    # 迁移前入库的文档全部是**同步**索引完成的（add_document 一次性切块+向量化），
    # 所以回填 ready 而不是让 server_default 的 pending 留在那儿——
    # 否则升级后每个历史文档都会显示成「排队中」，而根本没有任何任务在跑。
    op.execute("UPDATE knowledge_documents SET index_status = 'ready'")

    # 索引任务表：任务本身持久化，进程重启后未完成的任务还在，
    # 下一次轮询会接着做。
    op.create_table(
        'index_jobs',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('knowledge_base_id', sa.String(length=36), nullable=False),
        sa.Column('document_id', sa.String(length=36), nullable=False),
        sa.Column('filename', sa.String(length=200), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('error', sa.Text(), server_default=sa.text("('')"), nullable=False),
        sa.Column('chunk_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('source_path', sa.String(length=500), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(
            ['knowledge_base_id'], ['knowledge_bases.id'], ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['document_id'], ['knowledge_documents.id'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('index_jobs', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_index_jobs_knowledge_base_id'), ['knowledge_base_id'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_index_jobs_document_id'), ['document_id'], unique=False
        )
        batch_op.create_index(batch_op.f('ix_index_jobs_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_index_jobs_tenant_id'), ['tenant_id'], unique=False)


def downgrade() -> None:
    op.drop_table('index_jobs')

    with op.batch_alter_table('knowledge_documents', schema=None) as batch_op:
        batch_op.drop_column('index_error')
        batch_op.drop_column('index_status')
