"""add agent versions

Revision ID: c4e7a1b93d20
Revises: b8f3c1d47a92
Create Date: 2026-12-01 06:20:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'c4e7a1b93d20'
down_revision = 'b8f3c1d47a92'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Agent 的配置历史。
    #
    # snapshot 只装「回滚会改的字段」：name / description / system_prompt /
    # model / skill_names。工具授权（policy_rules）不在里面——回滚不该去动
    # 别人后来新建的策略规则。
    #
    # Agent 删了版本一起删（级联）：版本是 Agent 的从属数据，
    # 没有 Agent 的版本历史没有意义。审计记录不级联是另一回事。
    op.create_table(
        'agent_versions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('agent_id', sa.String(length=36), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('label', sa.String(length=120), nullable=True),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('changed', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.String(length=120), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('agent_id', 'version', name='uq_agent_versions_agent_version'),
    )
    with op.batch_alter_table('agent_versions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_agent_versions_agent_id'), ['agent_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_agent_versions_tenant_id'), ['tenant_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('agent_versions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_agent_versions_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_agent_versions_agent_id'))

    op.drop_table('agent_versions')
