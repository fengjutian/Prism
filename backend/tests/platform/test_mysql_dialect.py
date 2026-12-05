"""MySQL 方言校验：迁移必须能为 MySQL 8.0 渲染出合法 SQL。

本机没有 MySQL 服务时，用 Alembic 的离线模式（`--sql`）渲染 SQL 来验证方言
兼容性：不连接数据库，但会走真实的迁移脚本与 MySQL 方言编译器。

真正的服务端语义（默认值、索引长度、事务）由 `TEST_MYSQL_DSN` 指向的实例验证；
没有配置时那条用例跳过——跳过不等于通过，发布前应至少跑一次。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pymysql", reason="需要 pymysql 才能渲染 MySQL 方言")

BACKEND_ROOT = Path(__file__).resolve().parents[2]

# 与 test_postgres_dialect.py 保持同一份核心表清单。
TABLES = [
    "agents",
    "conversations",
    "messages",
    "tool_definitions",
    "policy_rules",
    "tool_invocations",
    "audit_logs",
    "api_keys",
    "runs",
    "run_events",
]

# 只用于离线渲染，不会真的连上去。
OFFLINE_URL = "mysql+pymysql://user:password@localhost:3306/agent_platform"


def _alembic_upgrade_sql() -> str:
    env = {
        **os.environ,
        "DATABASE_URL": OFFLINE_URL,
        "LOG_LEVEL": "WARNING",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return result.stdout


def test_migrations_render_for_mysql():
    sql = _alembic_upgrade_sql()

    for table in TABLES:
        assert f"CREATE TABLE {table}" in sql, f"{table} 未在 MySQL SQL 中出现"

    # 方言差异：MySQL 用 VARCHAR / JSON，且不应出现 SQLite 专有的批处理重建
    assert "VARCHAR(36)" in sql
    assert "JSONB" not in sql and "JSON" in sql
    assert "batch_alter_table" not in sql


def test_text_and_json_defaults_are_rendered_as_expressions():
    """MySQL 只接受括号表达式作 TEXT/JSON 的默认值，字面量会报 1101。"""
    sql = _alembic_upgrade_sql()

    assert "DEFAULT ('[]')" in sql
    assert "DEFAULT ('{}')" in sql
    for literal in ("DEFAULT '[]'", "DEFAULT '{}'", "DEFAULT 'null'"):
        assert literal not in sql, f"{literal} 在 MySQL 上不合法"
    # `key` / `match` 是 MySQL 保留字，必须被引用
    assert "`match`" in sql


def test_mysql_url_does_not_use_sqlite_batch_mode(monkeypatch):
    """render_as_batch 必须只在 SQLite 下开启。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "database_url", "mysql+pymysql://u:p@localhost/db")
    assert settings.is_mysql is True
    assert settings.is_postgres is False
    assert settings.is_sqlite is False

    monkeypatch.setattr(settings, "database_url", "sqlite:///./x.db")
    assert settings.is_mysql is False
    assert settings.is_sqlite is True


def test_model_text_and_json_defaults_are_portable():
    """ORM 模型里 TEXT/JSON 的 server_default 必须是括号表达式。

    迁移与模型是两份手写 schema；只改一边的话，MySQL 上 `create_all` /
    测试库与迁移出来的库会不一致。
    """
    from sqlalchemy import JSON, Text

    from app.models.entities import Base

    offenders = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            default = column.server_default
            if default is None or not isinstance(column.type, JSON | Text):
                continue
            if not str(default.arg).startswith("("):
                offenders.append(f"{table.name}.{column.name}={default.arg}")
    assert offenders == [], f"这些 TEXT/JSON 默认值在 MySQL 上会失败: {offenders}"


TEST_MYSQL_DSN = os.environ.get("TEST_MYSQL_DSN", "").strip()


@pytest.mark.skipif(
    not TEST_MYSQL_DSN,
    reason="需要 TEST_MYSQL_DSN 指向一个可写的 MySQL 8.0+ 空库",
)
def test_migrations_apply_and_match_models_on_mysql():
    """真实 MySQL：升级到 head，然后确认库结构与 ORM 模型完全一致。"""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.db.session import Base
    from app.models.entities import Agent

    env = {**os.environ, "DATABASE_URL": TEST_MYSQL_DSN, "LOG_LEVEL": "WARNING"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr[-3000:]

    engine = create_engine(TEST_MYSQL_DSN)
    try:
        with engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        relevant = [item for item in diff if "alembic_version" not in str(item)]
        assert relevant == [], f"迁移与模型不一致: {relevant}"

        # JSON 列真的能写能读回来（MySQL 的 JSON 类型不是 SQLite 的 TEXT）
        with Session(engine) as db:
            agent = Agent(name="mysql-dialect-test")
            db.add(agent)
            db.commit()
            loaded = db.scalars(
                select(Agent).where(Agent.name == "mysql-dialect-test", Agent.tenant_id == "default")
            ).one()
            assert loaded.tool_names == []
            assert loaded.labels == {}
            loaded.labels = {"env": "mysql"}
            db.commit()
            assert db.get(Agent, agent.id).labels == {"env": "mysql"}
            db.delete(loaded)
            db.commit()
    finally:
        engine.dispose()
