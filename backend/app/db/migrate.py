"""以编程方式运行 Alembic 迁移。

应用启动时自动 upgrade 到 head，取代原来的 Base.metadata.create_all：
schema 变更从此只有迁移这一条真相。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from app.core.config import settings

# backend/app/db/migrate.py -> backend/
BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"
ALEMBIC_DIR = BACKEND_ROOT / "alembic"


def build_alembic_config() -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    return config


def run_migrations() -> None:
    """把数据库升级到最新版本。空库会从零建表。"""
    config = build_alembic_config()
    _backup_before_upgrade(config)
    command.upgrade(config, "head")


def _backup_before_upgrade(config: Config) -> None:
    """SQLite 有待执行的迁移时先做一致性备份。

    Web、CLI、桌面和服务模式都经过同一个迁移入口，因此不能只在桌面模式保护数据。
    外部数据库由部署侧快照/备份策略负责；这里不在应用进程中猜测 ``pg_dump`` 或
    MySQL 工具的凭据与权限。
    """
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        return
    path = Path(url.database)
    if not path.is_file() or not path.stat().st_size:
        return
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            current = set(MigrationContext.configure(connection).get_current_heads())
    finally:
        engine.dispose()
    scripts = ScriptDirectory.from_config(config)
    heads = set(scripts.get_heads())
    if current == heads:
        return
    # Refuse an unknown revision before replacing any existing backup.
    for revision in current:
        scripts.get_revision(revision)
    backup = path.with_suffix(f".before-{'-'.join(sorted(heads))}.sqlite3")
    if backup.exists():
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        pending = Path(temporary.name)
    try:
        with closing(sqlite3.connect(str(path))) as source, closing(sqlite3.connect(str(pending))) as target:
            source.backup(target)
        pending.replace(backup)
    finally:
        pending.unlink(missing_ok=True)
