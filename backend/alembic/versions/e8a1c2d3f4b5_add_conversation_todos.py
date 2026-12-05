"""Add conversation-level todos for the write_todos tool."""

import sqlalchemy as sa
from alembic import op

revision = "e8a1c2d3f4b5"
# 接在 connector_instances 那条迁移之后：两条都基于 c7e1a9b4d2f0，
# 各接一条会产生两个 head，`alembic upgrade head` 直接报 MultipleHeads。
down_revision = "b3f92a1c7d54"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(
            sa.Column("todos", sa.JSON(), nullable=False, server_default=sa.text("('[]')"))
        )


def downgrade():
    with op.batch_alter_table("conversations") as batch:
        batch.drop_column("todos")
