"""add plugin hook bindings

Revision ID: e6b2c7d41f05
Revises: b7d3f1a92c08
Create Date: 2026-12-04 23:50:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'e6b2c7d41f05'
down_revision = 'b7d3f1a92c08'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('plugin_hook_bindings',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('plugin_name', sa.String(length=120), nullable=False),
    sa.Column('events', sa.JSON(), nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=36), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'plugin_name', name='uq_plugin_hook_bindings_scope'),
    )
    with op.batch_alter_table('plugin_hook_bindings', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_plugin_hook_bindings_plugin_name'), ['plugin_name'], unique=False)
        batch_op.create_index(batch_op.f('ix_plugin_hook_bindings_tenant_id'), ['tenant_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('plugin_hook_bindings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_plugin_hook_bindings_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_plugin_hook_bindings_plugin_name'))

    op.drop_table('plugin_hook_bindings')
