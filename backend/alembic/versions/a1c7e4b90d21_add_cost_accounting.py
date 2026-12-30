"""add cost accounting (run_costs + platform admin flag)

Revision ID: a1c7e4b90d21
Revises: f3c8d1e5a7b2
Create Date: 2026-12-02 10:05:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'a1c7e4b90d21'
down_revision = 'f3c8d1e5a7b2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 一次运行一条计费快照。金额用整数微单位（1e-6 币种单位），
    # 这样 SQLite / PostgreSQL 的求和结果一致，也不会有浮点累积误差。
    op.create_table(
        'run_costs',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('run_id', sa.String(length=40), nullable=False),
        sa.Column('agent_id', sa.String(length=36), nullable=True),
        sa.Column('model', sa.String(length=120), nullable=True),
        sa.Column('input_price_micros', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('output_price_micros', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('completion_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('input_cost_micros', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('output_cost_micros', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('total_cost_micros', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('currency', sa.String(length=8), nullable=False, server_default='USD'),
        # priced=False 表示价格表里没有这个模型：金额算不出来，不是 0 元
        sa.Column('priced', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_id', name='uq_run_costs_run_id'),
    )
    with op.batch_alter_table('run_costs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_run_costs_run_id'), ['run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_run_costs_agent_id'), ['agent_id'], unique=False)
        batch_op.create_index(
            batch_op.f('ix_run_costs_total_cost_micros'), ['total_cost_micros'], unique=False
        )
        batch_op.create_index(batch_op.f('ix_run_costs_tenant_id'), ['tenant_id'], unique=False)

    # 平台超管标记。**不能通过 API 授予**：它等于「看所有租户的账单」。
    with op.batch_alter_table('api_keys', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'is_platform_admin',
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )

    # 升级前只有引导密钥可能是「平台级」的，把它们标成超管，
    # 否则升级后第一个管理员也看不到跨租户用量，等于把功能锁死。
    #
    # 这里必须写 `true` 而不是 `1`：该列是 sa.Boolean()，PostgreSQL 是严格
    # 类型系统——`SET is_platform_admin = 1` 会报
    # 「column "is_platform_admin" is of type boolean but expression is of
    # type integer」（psycopg.errors.DatatypeMismatch），迁移直接失败。
    # SQLite 宽松所以本地测不出来，但真实 PG 实例一升级就炸。
    # `true` 在 SQLite / PostgreSQL / MySQL 上语义一致。
    op.execute(
        "UPDATE api_keys SET is_platform_admin = true "
        "WHERE role = 'admin' AND name LIKE 'bootstrap-admin-%'"
    )


def downgrade() -> None:
    with op.batch_alter_table('api_keys', schema=None) as batch_op:
        batch_op.drop_column('is_platform_admin')

    with op.batch_alter_table('run_costs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_run_costs_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_run_costs_total_cost_micros'))
        batch_op.drop_index(batch_op.f('ix_run_costs_agent_id'))
        batch_op.drop_index(batch_op.f('ix_run_costs_run_id'))

    op.drop_table('run_costs')
