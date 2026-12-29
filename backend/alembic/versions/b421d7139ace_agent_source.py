"""Persist evaluation provenance and classify legacy runner names once."""

import sqlalchemy as sa

from alembic import op

revision = "b421d7139ace"
down_revision = "5e6f7a8b9c0d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("source", sa.String(16), nullable=False, server_default="standard"))
    agents = sa.table("agents", sa.column("id"), sa.column("name"), sa.column("source"))
    db = op.get_bind()
    # Check case in Python because SQLite LIKE and some MySQL collations ignore case.
    rows = db.execute(sa.select(agents.c.id, agents.c.name).where(agents.c.name.like("eval:%:%"))).all()
    ids = [row.id for row in rows if row.name.startswith("eval:") and all(row.name.split(":", 2))]
    for start in range(0, len(ids), 500):
        db.execute(agents.update().where(agents.c.id.in_(ids[start:start + 500])).values(source="eval"))


def downgrade() -> None:
    op.drop_column("agents", "source")
