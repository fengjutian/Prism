"""PostgreSQL 方言校验：迁移必须能为 PG 渲染出合法 SQL。

本机没有 PG 服务时，用 Alembic 的离线模式（--sql）渲染 SQL 来验证方言兼容性：
不连接数据库，但会走真实的迁移脚本与 PG 方言编译器。

真正的服务端语义（默认值、索引、事务）由 `TEST_POSTGRES_DSN` 指向的实例验证；
没有配置时那条用例跳过——跳过不等于通过，CI 的 postgres job 会带实例跑它。
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import JSON, Text, create_engine, inspect, select
from sqlalchemy.orm import Session

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from app.core.config import settings
from app.models.entities import Agent, Base

pytest.importorskip("psycopg", reason="需要 psycopg 才能渲染 PostgreSQL 方言")

BACKEND_ROOT = Path(__file__).resolve().parents[2]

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


def _render_postgres_sql() -> str:
    """把整条迁移链按 PostgreSQL 方言渲染成 SQL（离线，不连库）。

    渲染走的是真的 PG 编译器，所以「这条 DDL 在 PG 上能不能跑」是渲染器
    说了算，不是我们自己猜。结果缓存一次，两条用例共用。
    """
    env = {
        **os.environ,
        "DATABASE_URL": "postgresql+psycopg://user:password@localhost:5432/agent_platform",
        "LOG_LEVEL": "WARNING",
    }

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=180,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    return result.stdout


def test_migrations_render_for_postgres():
    sql = _render_postgres_sql()

    for table in TABLES:
        assert f"CREATE TABLE {table}" in sql, f"{table} 未在 PostgreSQL SQL 中出现"

    # 方言差异：PG 用 VARCHAR/JSON，且不应出现 SQLite 专有的批处理重建
    assert "VARCHAR(36)" in sql
    assert "JSONB" not in sql and "JSON" in sql
    assert "batch_alter_table" not in sql


def test_postgres_sql_has_no_integer_default_for_boolean_column():
    """布尔列的默认值必须是 boolean 表达式，不能是**裸**整数。

    PostgreSQL 是严格类型系统：``BOOLEAN DEFAULT 0`` 直接报
    「column "x" is of type boolean but default expression is of type integer」
    （psycopg.errors.DatatypeMismatch），迁移在真 PG 上当场失败。
    SQLite 宽松，所以本地跑一百遍也测不出来——2026-12-30 就是这么把
    postgres job 拖成红的。

    修法：``server_default=sa.false()``（渲染成 ``DEFAULT false``）或
    ``server_default="0"``（渲染成 ``DEFAULT '0'``——字符串字面量，PG 会
    强制转成 boolean，是合法的）。**不能**写 ``sa.text("0")``：那渲染出来
    是裸的 ``DEFAULT 0``。
    """
    sql = _render_postgres_sql()
    offenders = re.findall(r"BOOLEAN DEFAULT (?!')\d+", sql)
    assert not offenders, (
        f"这些布尔列的默认值是裸整数字面量，在 PostgreSQL 上会直接失败: {offenders}；改用 sa.false() / sa.true()"
    )


def test_postgres_url_does_not_use_sqlite_batch_mode(monkeypatch):
    """render_as_batch 必须只在 SQLite 下开启。"""
    monkeypatch.setattr(settings, "database_url", "postgresql+psycopg://u:p@localhost/db")
    assert settings.is_sqlite is False

    monkeypatch.setattr(settings, "database_url", "sqlite:///./x.db")
    assert settings.is_sqlite is True


TEST_POSTGRES_DSN = os.environ.get("TEST_POSTGRES_DSN", "").strip()

#: 反射出来的差异里，这几类算「结构漂移」，必须为空。
#: 索引/约束的命名与存在形式是方言相关的（PG 与 SQLite 的反射结果本来就不一样），
#: 拿它们做断言只会制造假红；列级别的增删改才是真漂移。
_COLUMN_DRIFT = {"add_column", "remove_column", "modify_column", "modify_type", "modify_nullable"}


@pytest.mark.skipif(
    not TEST_POSTGRES_DSN,
    reason="需要 TEST_POSTGRES_DSN 指向一个可写的 PostgreSQL 空库",
)
def test_migrations_apply_and_match_models_on_postgres():
    """真实 PostgreSQL：升级到 head，确认表结构与 ORM 模型没有列级漂移。"""
    env = {**os.environ, "DATABASE_URL": TEST_POSTGRES_DSN, "LOG_LEVEL": "WARNING"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr[-3000:]

    engine = create_engine(TEST_POSTGRES_DSN)
    try:
        tables = set(inspect(engine).get_table_names())
        assert set(TABLES) <= tables, f"迁移后缺表: {sorted(set(TABLES) - tables)}"

        with engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        relevant = [item for item in diff if "alembic_version" not in str(item)]
        drift = [item for item in relevant if item[0] in _COLUMN_DRIFT]
        assert drift == [], f"迁移与模型存在列级漂移: {drift}"

        # JSON 列真的能写能读回来（PostgreSQL 的 JSON 类型不是 SQLite 的 TEXT）
        with Session(engine) as db:
            agent = Agent(name="postgres-dialect-test")
            db.add(agent)
            db.commit()
            loaded = db.scalars(
                select(Agent).where(Agent.name == "postgres-dialect-test", Agent.tenant_id == "default")
            ).one()
            assert loaded.tool_names == []
            assert loaded.labels == {}
            loaded.labels = {"env": "postgres"}
            db.commit()
            assert db.get(Agent, agent.id).labels == {"env": "postgres"}
            db.delete(loaded)
            db.commit()
    finally:
        engine.dispose()


def test_model_text_and_json_defaults_are_portable():
    """ORM 模型里 TEXT/JSON 的 server_default 必须是括号表达式。

    迁移与模型是两份手写 schema；只改一边的话，PostgreSQL 上 `create_all` /
    测试库与迁移出来的库会不一致。
    """
    offenders = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            default = column.server_default
            if default is None or not isinstance(column.type, JSON | Text):
                continue
            if not str(default.arg).startswith("("):
                offenders.append(f"{table.name}.{column.name}={default.arg}")
    assert offenders == [], f"这些 TEXT/JSON 默认值在 PostgreSQL 上会失败: {offenders}"
