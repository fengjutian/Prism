"""add workflow executions

Revision ID: f5c18e3a7b90
Revises: e2f9a4c7d013
Create Date: 2026-12-02 11:45:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'f5c18e3a7b90'
down_revision = 'e2f9a4c7d013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'workflow_executions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('kind', sa.String(length=40), nullable=False, server_default='agent_run'),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('step', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('payload', sa.JSON(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column('output', sa.JSON(), nullable=True),
        sa.Column('error_code', sa.String(length=40), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('workflow_executions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_workflow_executions_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_workflow_executions_tenant_id'), ['tenant_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('workflow_executions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_workflow_executions_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_workflow_executions_status'))
    op.drop_table('workflow_executions')
