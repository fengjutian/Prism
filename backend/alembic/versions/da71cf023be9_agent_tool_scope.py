"""Make agent tool scope explicit and track the installed template baseline."""

import sqlalchemy as sa

from alembic import op

revision = "da71cf023be9"
down_revision = "b421d7139ace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("tool_scope", sa.String(16), nullable=True))
    op.add_column("agents", sa.Column("template_state", sa.JSON(), nullable=True))
    context = op.get_context()
    if context.as_sql:
        # 离线（`--sql`）模式没有可查询的连接：这里只该产出 DDL。
        # 范围回填依赖 Python 侧比对，留给在线迁移执行。
        return
    agents = sa.table("agents", sa.column("id"), sa.column("tool_names", sa.JSON()), sa.column("tool_scope"))
    db = op.get_bind()
    for key, names in db.execute(sa.select(agents.c.id, agents.c.tool_names)).all():
        db.execute(
            agents.update().where(agents.c.id == key).values(tool_scope="allowlist" if names else "all_allowed")
        )


def downgrade() -> None:
    db = op.get_bind()
    agents = sa.table("agents", sa.column("tool_names", sa.JSON()), sa.column("tool_scope"))
    for mode, names in db.execute(sa.select(agents.c.tool_scope, agents.c.tool_names)):
        if mode == "none" or (mode == "allowlist" and not names):
            raise RuntimeError("Legacy scope cannot represent a disabled or empty allowlist")
    op.drop_column("agents", "template_state")
    op.drop_column("agents", "tool_scope")
