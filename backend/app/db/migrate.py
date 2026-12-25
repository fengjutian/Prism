"""以编程方式运行 Alembic 迁移。

应用启动时自动 upgrade 到 head，取代原来的 Base.metadata.create_all：
schema 变更从此只有迁移这一条真相。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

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


PRISM_MIGRATION_LOCK_KEY = 0x505249534D000001
PRISM_MIGRATION_LOCK_NAME = "prism_migrations"


@contextmanager
def _migration_guard(url: URL):
    """PG/MySQL 用数据库级命名锁串行化多副本同时启动时的迁移。"""
    backend = url.get_backend_name()
    if backend not in {"postgresql", "mysql"}:
        yield
        return
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            if backend == "postgresql":
                connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": PRISM_MIGRATION_LOCK_KEY})
                try:
                    yield
                finally:
                    connection.execute(
                        text("SELECT pg_advisory_unlock(:key)"),
                        {"key": PRISM_MIGRATION_LOCK_KEY},
                    )
            else:
                connection.execute(
                    text("SELECT GET_LOCK(:name, :timeout)"),
                    {"name": PRISM_MIGRATION_LOCK_NAME, "timeout": 300},
                )
                try:
                    yield
                finally:
                    connection.execute(
                        text("SELECT RELEASE_LOCK(:name)"),
                        {"name": PRISM_MIGRATION_LOCK_NAME},
                    )
    finally:
        engine.dispose()


def run_migrations() -> None:
    """把数据库升级到最新版本。空库会从零建表。"""
    config = build_alembic_config()
    with _migration_guard(make_url(settings.database_url)):
        _backup_before_upgrade(config)
        command.upgrade(config, "head")


def schema_is_current() -> bool:
    """当前数据库 revision 是否等于 Alembic head（供 readiness 使用）。"""
    config = build_alembic_config()
    current, heads = _database_revisions(config, make_url(settings.database_url))
    return bool(heads) and current == heads


def _backup_before_upgrade(config: Config) -> None:
    """数据库有待执行的迁移时先做一致性备份。

    Web、CLI、桌面和服务模式都经过同一个迁移入口，因此不能只在桌面模式保护数据。
    PostgreSQL/MySQL 使用官方 dump 工具；工具缺失或备份失败时拒绝继续迁移。
    """
    url = make_url(settings.database_url)
    backend = url.get_backend_name()
    if backend not in {"sqlite", "postgresql", "mysql"} or not url.database:
        return
    if backend == "sqlite":
        path = Path(url.database)
        if not path.is_file() or not path.stat().st_size:
            return
    current, heads = _database_revisions(config, url)
    if current == heads:
        return
    scripts = ScriptDirectory.from_config(config)
    # Refuse an unknown revision before replacing any existing backup.
    for revision in current:
        scripts.get_revision(revision)
    if backend == "sqlite":
        _backup_sqlite(path, heads)
        return
    _backup_external_database(url, heads)


def _database_revisions(config: Config, url) -> tuple[set[str], set[str]]:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            current = set(MigrationContext.configure(connection).get_current_heads())
    finally:
        engine.dispose()
    return current, set(ScriptDirectory.from_config(config).get_heads())


def _backup_sqlite(path: Path, heads: set[str]) -> None:
    directory = path.parent / "backups" / "database"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = directory / f"{path.stem}.before-{'-'.join(sorted(heads))}.sqlite3"
    if backup.is_file() and backup.stat().st_size:
        return
    with NamedTemporaryFile(dir=directory, delete=False) as temporary:
        pending = Path(temporary.name)
    try:
        with closing(sqlite3.connect(str(path))) as source, closing(sqlite3.connect(str(pending))) as target:
            source.backup(target)
        pending.replace(backup)
    finally:
        pending.unlink(missing_ok=True)


def _backup_external_database(url, heads: set[str]) -> Path:
    backend = url.get_backend_name()
    tool_names = ("pg_dump",) if backend == "postgresql" else ("mysqldump", "mariadb-dump")
    tool = next((path for name in tool_names if (path := shutil.which(name))), None)
    if tool is None:
        names = " / ".join(tool_names)
        raise RuntimeError(f"数据库迁移前备份需要 {names}，但 PATH 中未找到")

    backup_dir = Path(os.environ.get("DATABASE_BACKUP_DIR", BACKEND_ROOT / ".local/database-backups"))
    if not backup_dir.is_absolute():
        backup_dir = BACKEND_ROOT / backup_dir
    backup_dir.mkdir(parents=True, exist_ok=True)
    identity = url.render_as_string(hide_password=True)
    digest = hashlib.sha256(identity.encode()).hexdigest()[:12]
    revision = "-".join(sorted(heads)) or "head"
    database = "".join(char if char.isalnum() or char in "._-" else "_" for char in url.database)
    database = database[:80] or "database"
    suffix = ".dump" if backend == "postgresql" else ".sql"
    target = backup_dir / f"{backend}-{database}-{digest}.before-{revision}{suffix}"
    if target.exists() and target.stat().st_size:
        return target

    with NamedTemporaryFile(dir=backup_dir, suffix=suffix, delete=False) as temporary:
        pending = Path(temporary.name)
    pending.unlink(missing_ok=True)
    env = os.environ.copy()
    command = _dump_command(tool, url, pending, env)
    try:
        subprocess.run(command, env=env, capture_output=True, text=True, check=True, timeout=3600)
        if not pending.is_file() or not pending.stat().st_size:
            raise RuntimeError(f"{Path(tool).name} 未生成有效备份文件")
        pending.chmod(0o600)
        pending.replace(target)
        return target
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "unknown error").strip()[-1000:]
        raise RuntimeError(f"数据库迁移前备份失败：{detail}") from exc
    finally:
        pending.unlink(missing_ok=True)


def _dump_command(tool: str, url, output: Path, env: dict[str, str]) -> list[str]:
    backend = url.get_backend_name()
    if backend == "postgresql":
        if url.host:
            env["PGHOST"] = url.host
        if url.port:
            env["PGPORT"] = str(url.port)
        if url.username:
            env["PGUSER"] = url.username
        if url.password:
            env["PGPASSWORD"] = url.password
        if sslmode := url.query.get("sslmode"):
            env["PGSSLMODE"] = sslmode
        return [tool, "--format=custom", "--no-password", "--file", str(output), url.database]

    command = [tool, "--single-transaction", "--routines", "--events", "--triggers"]
    if url.host:
        command.extend(["--host", url.host])
    if url.port:
        command.extend(["--port", str(url.port)])
    if url.username:
        command.extend(["--user", url.username])
    if url.password:
        env["MYSQL_PWD"] = url.password
    command.extend([f"--result-file={output}", url.database])
    return command
