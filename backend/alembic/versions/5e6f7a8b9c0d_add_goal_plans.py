"""add goal plans table

Revision ID: 5e6f7a8b9c0d
Revises: e6f7a8b9c0d1
Create Date: 2026-12-28 10:30:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '5e6f7a8b9c0d'
down_revision = 'e6f7a8b9c0d1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'goal_plans',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.Column('plan_id', sa.String(length=36), nullable=False),
        sa.Column('goal', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('plan', sa.JSON(), nullable=False),
        sa.Column('stage_total', sa.Integer(), nullable=False),
        sa.Column('stage_passed', sa.Integer(), nullable=False),
        sa.Column('conversation_id', sa.String(length=36), nullable=True),
        sa.Column('origin_conversation_id', sa.String(length=36), nullable=True),
        sa.Column('run_id', sa.String(length=40), nullable=True),
        sa.Column('agent_id', sa.String(length=36), nullable=True),
        sa.Column('handoff_from', sa.String(length=36), nullable=True),
        sa.Column('handoffs', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('goal_plans', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_goal_plans_conversation_id'), ['conversation_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_goal_plans_plan_id'), ['plan_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_goal_plans_run_id'), ['run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_goal_plans_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_goal_plans_tenant_id'), ['tenant_id'], unique=False)
        batch_op.create_index(
            batch_op.f('ix_goal_plans_tenant_conversation'), ['tenant_id', 'conversation_id'], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table('goal_plans', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_goal_plans_tenant_conversation'))
        batch_op.drop_index(batch_op.f('ix_goal_plans_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_goal_plans_status'))
        batch_op.drop_index(batch_op.f('ix_goal_plans_run_id'))
        batch_op.drop_index(batch_op.f('ix_goal_plans_plan_id'))
        batch_op.drop_index(batch_op.f('ix_goal_plans_conversation_id'))
    op.drop_table('goal_plans')
