"""Allow guardrail directions such as tool_result on strict databases."""

import sqlalchemy as sa

from alembic import op

revision = "8e91b712ad35"
down_revision = "4f6bd03128a7"
branch_labels = None
depends_on = None

_TABLES = ("guardrail_policies", "guardrail_events")


def upgrade():
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                "direction", existing_type=sa.String(10), type_=sa.String(24), existing_nullable=False
            )


def downgrade():
    for table in _TABLES:
        relation = sa.table(table, sa.column("direction"))
        query = sa.select(relation.c.direction).where(sa.func.length(relation.c.direction) > 10).limit(1)
        if op.get_bind().scalar(query) is not None:
            raise RuntimeError("Cannot narrow guardrail directions without losing data")
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                "direction", existing_type=sa.String(24), type_=sa.String(10), existing_nullable=False
            )
