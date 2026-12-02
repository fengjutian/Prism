"""add gateway quota tables + run provider_id/usage_source

Revision ID: c7d2e8b3a415
Revises: f5c18e3a7b90
Create Date: 2026-12-02 11:20:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'c7d2e8b3a415'
down_revision = 'f5c18e3a7b90'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 配额上限：只有非敏感的数字进库，凭据永远不进库。
    op.create_table(
        'quota_limits',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('scope_type', sa.String(length=20), nullable=False),
        sa.Column('scope_id', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('window_kind', sa.String(length=10), nullable=False),
        sa.Column('limit_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('limit_runs', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'tenant_id',
            'scope_type',
            'scope_id',
            'window_kind',
            name='uq_quota_limits_scope',
        ),
    )
    with op.batch_alter_table('quota_limits', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_quota_limits_scope_type'), ['scope_type'], unique=False)
        batch_op.create_index(batch_op.f('ix_quota_limits_tenant_id'), ['tenant_id'], unique=False)

    # 当前窗口的实时用量。reserved = 已预留未结算，consumed = 已结算；
    # 两者相加才是真正占用的额度。
    op.create_table(
        'quota_ledgers',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('scope_type', sa.String(length=20), nullable=False),
        sa.Column('scope_id', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('window_kind', sa.String(length=10), nullable=False),
        sa.Column('window_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('reserved_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('consumed_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('reserved_runs', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('consumed_runs', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'tenant_id',
            'scope_type',
            'scope_id',
            'window_kind',
            'window_start',
            name='uq_quota_ledgers_window',
        ),
    )
    with op.batch_alter_table('quota_ledgers', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_quota_ledgers_scope_type'), ['scope_type'], unique=False)
        batch_op.create_index(batch_op.f('ix_quota_ledgers_tenant_id'), ['tenant_id'], unique=False)

    # 一次模型请求的预留凭证：held → settled / released / expired。
    op.create_table(
        'quota_reservations',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('run_id', sa.String(length=40), nullable=False),
        sa.Column('ledger_id', sa.String(length=36), nullable=False),
        sa.Column('reserved_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('settled_tokens', sa.Integer(), nullable=True),
        sa.Column('state', sa.String(length=20), nullable=False, server_default='held'),
        sa.Column('run_counted', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('quota_reservations', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_quota_reservations_run_id'), ['run_id'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_quota_reservations_ledger_id'), ['ledger_id'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_quota_reservations_state'), ['state'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_quota_reservations_expires_at'), ['expires_at'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_quota_reservations_tenant_id'), ['tenant_id'], unique=False
        )

    # runs：实际服务这次运行的上游 + token 来源。
    # 与 model 分开记：model 是逻辑模型 id（报表口径不变），
    # provider_id 是这次实际打到谁。改路由之前的历史行为空。
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('provider_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('usage_source', sa.String(length=20), nullable=True))
        batch_op.create_index(batch_op.f('ix_runs_provider_id'), ['provider_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_runs_provider_id'))
        batch_op.drop_column('usage_source')
        batch_op.drop_column('provider_id')

    with op.batch_alter_table('quota_reservations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_quota_reservations_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_quota_reservations_expires_at'))
        batch_op.drop_index(batch_op.f('ix_quota_reservations_state'))
        batch_op.drop_index(batch_op.f('ix_quota_reservations_ledger_id'))
        batch_op.drop_index(batch_op.f('ix_quota_reservations_run_id'))
    op.drop_table('quota_reservations')

    with op.batch_alter_table('quota_ledgers', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_quota_ledgers_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_quota_ledgers_scope_type'))
    op.drop_table('quota_ledgers')

    with op.batch_alter_table('quota_limits', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_quota_limits_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_quota_limits_scope_type'))
    op.drop_table('quota_limits')
