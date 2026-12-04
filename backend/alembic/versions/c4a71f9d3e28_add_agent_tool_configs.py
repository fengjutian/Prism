"""add agent tool configs

Revision ID: c4a71f9d3e28
Revises: 3fc82a76b0d1
Create Date: 2026-12-04 23:40:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'c4a71f9d3e28'
down_revision = '3fc82a76b0d1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('agent_tool_configs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('agent_id', sa.String(length=36), nullable=False),
    sa.Column('tool_name', sa.String(length=120), nullable=False),
    sa.Column('config', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=36), nullable=False),
    sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint(
        'tenant_id', 'agent_id', 'tool_name', name='uq_agent_tool_configs_scope'
    ),
    )
    with op.batch_alter_table('agent_tool_configs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_agent_tool_configs_agent_id'), ['agent_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_agent_tool_configs_tenant_id'), ['tenant_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_agent_tool_configs_tool_name'), ['tool_name'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('agent_tool_configs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_agent_tool_configs_tool_name'))
        batch_op.drop_index(batch_op.f('ix_agent_tool_configs_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_agent_tool_configs_agent_id'))

    op.drop_table('agent_tool_configs')
