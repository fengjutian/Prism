"""Add crawl jobs for the standalone web crawler page.

The crawler itself is ``scripts/crawl_site.py``. This table only records the
job parameters and status; pages and files live under ``CRAWLER_DATA_DIR`` and
are read back from ``manifest.jsonl``.

See ``docs/features/tools/standalone-crawler.md``.
"""

import sqlalchemy as sa

from alembic import op

revision = "c9e4b2a7d610"
down_revision = "a7f3c2d8e901"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "crawl_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("seed_urls", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
        sa.Column("max_depth", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("max_pages", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("delay_seconds", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("same_origin", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("respect_robots", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("output_dir", sa.String(1024), nullable=False, server_default=""),
        sa.Column("saved_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("returncode", sa.Integer(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("created_by", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_crawl_jobs_tenant_id", "crawl_jobs", ["tenant_id"])
    op.create_index("ix_crawl_jobs_status", "crawl_jobs", ["status"])


def downgrade():
    op.drop_index("ix_crawl_jobs_status", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_tenant_id", table_name="crawl_jobs")
    op.drop_table("crawl_jobs")
