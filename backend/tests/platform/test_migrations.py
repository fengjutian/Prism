"""迁移与模型一致性。

`alembic_version` 是 Alembic 自己的记账表，不参与比较。
"""

import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import inspect
from sqlalchemy.engine import make_url

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from app.db import migrate
from app.db.session import Base, engine

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def test_sqlite_migration_snapshot_directory(tmp_path):
    database = tmp_path / "project.v1.db"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE notes (id INTEGER)")
        db.execute("INSERT INTO notes VALUES (1)")
    db.close()
    migrate._backup_sqlite(database, {"b", "a"})
    snapshot = tmp_path / "backups/database/project.v1.before-a-b.sqlite3"
    assert not list(tmp_path.glob("*.sqlite3"))
    assert list(snapshot.parent.iterdir()) == [snapshot]
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO notes VALUES (2)")
    db.close()
    migrate._backup_sqlite(database, {"a", "b"})
    with sqlite3.connect(snapshot) as backup:
        assert backup.execute("SELECT id FROM notes").fetchall() == [(1,)]
    backup.close()


def test_run_migrations_always_backs_up_before_upgrade(monkeypatch):
    """Web/CLI/服务模式共用同一个保护顺序，不再依赖桌面环境变量。"""
    config = object()
    calls = []
    monkeypatch.setattr(migrate, "build_alembic_config", lambda: config)
    monkeypatch.setattr(migrate, "_backup_before_upgrade", lambda value: calls.append(("backup", value)))
    monkeypatch.setattr(migrate.command, "upgrade", lambda value, target: calls.append((target, value)))

    migrate.run_migrations()

    assert calls == [("backup", config), ("head", config)]


@pytest.mark.parametrize(
    ("dsn", "tool_name", "password_env", "suffix"),
    [
        ("postgresql+psycopg://user:secret@db.test:5433/prism", "pg_dump", "PGPASSWORD", ".dump"),
        ("mysql+pymysql://user:secret@db.test:3307/prism", "mysqldump", "MYSQL_PWD", ".sql"),
    ],
)
def test_external_backup_uses_official_dump_tool_without_password_in_args(
    tmp_path, monkeypatch, dsn, tool_name, password_env, suffix
):
    calls = []
    monkeypatch.setenv("DATABASE_BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: f"/tools/{name}" if name == tool_name else None)

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        output_arg = (
            next(value for value in command if value.startswith("--result-file="))
            if tool_name == "mysqldump"
            else None
        )
        output = Path(output_arg.split("=", 1)[1]) if output_arg else Path(command[command.index("--file") + 1])
        output.write_bytes(b"database backup")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(migrate.subprocess, "run", fake_run)

    backup = migrate._backup_external_database(make_url(dsn), {"revision_1"})

    assert backup.suffix == suffix
    assert backup.read_bytes() == b"database backup"
    command, options = calls[0]
    assert "secret" not in " ".join(command)
    assert options["env"][password_env] == "secret"
    assert options["check"] is True


def test_external_backup_refuses_migration_when_dump_tool_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(migrate.shutil, "which", lambda _name: None)

    with pytest.raises(RuntimeError, match="pg_dump"):
        migrate._backup_external_database(
            make_url("postgresql+psycopg://user:secret@db.test/prism"), {"revision_1"}
        )


def test_external_database_at_head_skips_dump(monkeypatch):
    monkeypatch.setattr(migrate.settings, "database_url", "postgresql+psycopg://u:p@db.test/prism")
    monkeypatch.setattr(migrate, "_database_revisions", lambda config, url: ({"head_1"}, {"head_1"}))
    monkeypatch.setattr(
        migrate,
        "_backup_external_database",
        lambda *args: pytest.fail("database at head must not be dumped"),
    )

    migrate._backup_before_upgrade(object())


def _alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
        "LOG_LEVEL": "WARNING",
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )


def test_migrations_are_up_to_date_and_match_models(client):
    """迁移执行后的库结构必须与 ORM 模型完全一致（防止迁移与模型漂移）。"""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        diff = compare_metadata(context, Base.metadata)

    relevant = [item for item in diff if "alembic_version" not in str(item)]
    assert relevant == [], f"迁移与模型不一致: {relevant}"


def test_expected_tables_exist(client):
    tables = set(inspect(engine).get_table_names())
    assert {"agents", "conversations", "messages"} <= tables


def _scan_literal_text_defaults(directory: Path) -> list[str]:
    """扫目录里的 .py，返回带字面量 server_default 的 Text / JSON 列声明。

    只看同一次列声明里的类型与默认值，避免「同一行里既有 Text 注释
    又有 VARCHAR 的字面量默认值」这种误报。
    """
    column_call = re.compile(
        r"(?:mapped_column|sa\.Column)\s*\(.*?\b(?:Text|LargeBinary|JSON)\b.*?"
        r'server_default\s*=\s*["\']'
    )
    offenders: list[str] = []
    for path in sorted(directory.glob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if column_call.search(line):
                offenders.append(f"{path.name}:{lineno}: {line.strip()}")
    return offenders


def test_text_and_json_columns_never_use_literal_server_defaults():
    """Text / JSON 列不能带字面量 server_default。

    MySQL 不允许 BLOB / TEXT / JSON 列有字面量默认值，直接报 1101
    "BLOB, TEXT, GEOMETRY or JSON column can't have a default value"。
    SQLite 和 PostgreSQL 都接受，所以本地测试全绿、MySQL 上却在
    `alembic upgrade head` 崩掉——MySQL 那条路径此前一直没被真正验证过。

    正确写法是表达式默认值（MySQL 8.0.13+ 支持）：
    迁移里 `server_default=sa.text("('')")`，模型里 `server_default=text("('')")`。

    这条测试同时扫迁移脚本和 ORM 模型：两边都要干净，否则 create_all
    （测试与本地初始化走的路径）会在 MySQL 上生成非法 DDL。
    """
    offenders = _scan_literal_text_defaults(BACKEND_ROOT / "alembic" / "versions")
    offenders += _scan_literal_text_defaults(BACKEND_ROOT / "app" / "models")
    assert not offenders, (
        "Text/JSON 列带了字面量 server_default，MySQL 会报 1101。"
        "改成表达式默认值：迁移用 sa.text(\"('')\")，模型用 text(\"('')\")。\n" + "\n".join(offenders)
    )


def test_text_default_guard_actually_catches_violations(tmp_path):
    """护栏本身要能抓得住——只会通过的检查等于没有检查。"""
    (tmp_path / "bad_migration.py").write_text(
        'sa.Column("summary", sa.Text(), nullable=False, server_default=""),\n'
        'error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")\n',
        encoding="utf-8",
    )
    offenders = _scan_literal_text_defaults(tmp_path)
    assert len(offenders) == 2, offenders

    (tmp_path / "good_migration.py").write_text(
        'sa.Column("summary", sa.Text(), nullable=False, server_default=sa.text("(\'\')")),\n'
        'error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("(\'\')"))\n'
        'status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")\n',
        encoding="utf-8",
    )
    offenders = _scan_literal_text_defaults(tmp_path)
    assert len(offenders) == 2, offenders

    (tmp_path / "good_migration.py").write_text(
        'sa.Column("summary", sa.Text(), nullable=False, server_default=sa.text("(\'\')")),\n'
        'error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("(\'\')"))\n'
        'status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")\n',
        encoding="utf-8",
    )
    flagged_good = [item for item in _scan_literal_text_defaults(tmp_path) if "good_migration" in item]
    assert flagged_good == [], f"合规写法不该被判出来：{flagged_good}"


def test_upgrade_with_existing_rows_adds_skill_names(tmp_path):
    """回归：新增 NOT NULL 列必须能在已有数据的库上完成升级。"""
    db_path = tmp_path / "existing.db"

    # 先升到引入 skill_names 之前的那一版
    result = _alembic(db_path, "upgrade", "f923738b6a21")
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "INSERT INTO agents "
            "(id, name, description, system_prompt, model, created_at, updated_at) "
            "VALUES ('a1', 'old agent', NULL, 'you are helpful', 'm', "
            "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        )
        connection.commit()

    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as connection:
        row = connection.execute("SELECT skill_names FROM agents WHERE id = 'a1'").fetchone()

    assert row is not None
    assert row[0] == "[]"


def test_tenant_migration_backfills_existing_rows(tmp_path):
    """回归：加 tenant_id 时已有数据必须被回填成默认租户，而不是升级失败或变 NULL。"""
    db_path = tmp_path / "pre_tenant.db"

    # 先升到引入租户隔离之前的那一版
    result = _alembic(db_path, "upgrade", "92fff69ba6f8")
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "INSERT INTO agents "
            "(id, name, description, system_prompt, model, skill_names, created_at, updated_at) "
            "VALUES ('a1', 'legacy', NULL, 'p', 'm', '[]', "
            "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        )
        connection.execute(
            "INSERT INTO tool_definitions "
            "(id, name, description, input_schema, permissions, timeout_seconds, "
            " execution_type, config, enabled, created_at, updated_at) "
            "VALUES ('t1', 'legacy_tool', '', '{}', '[]', 10, 'builtin', NULL, 1, "
            "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        )
        connection.commit()

    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as connection:
        agent_tenant = connection.execute("SELECT tenant_id FROM agents WHERE id = 'a1'").fetchone()
        tool_tenant = connection.execute("SELECT tenant_id FROM tool_definitions WHERE id = 't1'").fetchone()

    assert agent_tenant == ("default",)
    assert tool_tenant == ("default",)


def test_sqlite_upgrade_preserves_existing_knowledge_index(tmp_path):
    """引入异步索引后，历史文档和分块仍可用，无需重新排队。"""
    db_path = tmp_path / "pre_index_queue.db"
    result = _alembic(db_path, "upgrade", "c4e7a1b93d20")
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "INSERT INTO knowledge_bases "
            "(id, name, description, embedding_model, chunk_count, created_at, tenant_id) "
            "VALUES ('kb1', 'legacy', '', 'remote:legacy', 1, CURRENT_TIMESTAMP, 'tenant-a')"
        )
        connection.execute(
            "INSERT INTO knowledge_documents "
            "(id, knowledge_base_id, name, content, chunk_count, created_at, tenant_id) "
            "VALUES ('doc1', 'kb1', 'legacy.txt', 'old text', 1, CURRENT_TIMESTAMP, 'tenant-a')"
        )
        connection.execute(
            "INSERT INTO knowledge_chunks "
            "(id, knowledge_base_id, document_id, seq, text, embedding, created_at, tenant_id) "
            "VALUES ('chunk1', 'kb1', 'doc1', 0, 'old text', '[1.0]', "
            "CURRENT_TIMESTAMP, 'tenant-a')"
        )

    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as connection:
        document = connection.execute(
            "SELECT content, chunk_count, tenant_id, index_status, index_error "
            "FROM knowledge_documents WHERE id = 'doc1'"
        ).fetchone()
        chunk = connection.execute(
            "SELECT document_id, text, embedding, tenant_id FROM knowledge_chunks WHERE id = 'chunk1'"
        ).fetchone()
        jobs = connection.execute("SELECT id FROM index_jobs WHERE document_id = 'doc1'").fetchall()
        postings = connection.execute(
            "SELECT term, knowledge_base_id, tenant_id FROM knowledge_chunk_terms "
            "WHERE chunk_id = 'chunk1' ORDER BY term"
        ).fetchall()
        vector_buckets = connection.execute(
            "SELECT knowledge_base_id, tenant_id, COUNT(DISTINCT bucket) "
            "FROM knowledge_chunk_vector_buckets WHERE chunk_id = 'chunk1' "
            "GROUP BY knowledge_base_id, tenant_id"
        ).fetchall()
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()

    assert document == ("old text", 1, "tenant-a", "ready", "")
    assert chunk == ("doc1", "old text", "[1.0]", "tenant-a")
    assert jobs == []
    assert postings == [("old", "kb1", "tenant-a"), ("text", "kb1", "tenant-a")]
    assert vector_buckets == [("kb1", "tenant-a", 6)]
    assert violations == []
