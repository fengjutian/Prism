"""备份自动调度 + 远端镜像。

覆盖六件事：

1. 手动落盘 → 存进 StorageBackend → 再导回来，数据一致；
2. 远端 WebDAV 镜像可写可读（复用现成的假 WebDAV 服务器，不重复造一个）；
3. 按 cron 表达式触发，且同一分钟不重复；
4. 保留份数生效；
5. 失败写审计（`backup.failed`）且**不中断**其它租户的调度；
6. 默认关闭时现有行为不变（不产生任何备份记录，手动导出的响应不变）。
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

# 复用现成的假 WebDAV 服务器（与 test_storage_webdav.py 同一份实现，不重复造一个）。
from test_storage_webdav import _FakeWebDavHandler, _FakeWebDavServer

from app.core.config import settings
from app.core.tenancy import current_tenant
from app.db.session import SessionLocal
from app.models.entities import BackupRun
from app.services.backup import scheduler as backup_scheduler
from app.services.backup.scheduler import (
    STATUS_FAILED,
    STATUS_SUCCEEDED,
    TRIGGER_SCHEDULED,
    perform_backup,
    run_due_backups,
)
from app.services.backup.store import list_backup_keys, read_backup
from app.services.storage import get_storage_backend

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


@pytest.fixture
def fake_webdav():
    """起一个假 WebDAV 服务器（实现复用 test_storage_webdav.py 那一份）。"""
    server = _FakeWebDavServer(("127.0.0.1", 0), _FakeWebDavHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _use_local_storage(tmp_path, monkeypatch) -> None:
    """把存储后端切到本地目录，并指向临时目录（不碰仓库里的 artifacts）。"""
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path / "artifacts"))


def _seed(client) -> None:
    """造一点数据：技能 + 记忆。"""
    client.post(
        "/api/v1/skills",
        json={"name": "polite", "description": "礼貌", "instructions": "总是礼貌"},
    )
    client.post("/api/v1/memories", json={"content": "用户偏好深色主题"})


# ---------------------------------------------------------------------------
# 1. 手动落盘 → 写本地 StorageBackend → 再导入，数据一致
# ---------------------------------------------------------------------------


def test_manual_snapshot_is_written_and_can_be_imported_again(
    client, agent, tmp_path, monkeypatch
):
    _use_local_storage(tmp_path, monkeypatch)
    _seed(client)

    response = client.post("/api/v1/backup/snapshot")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == STATUS_SUCCEEDED
    assert body["trigger"] == "manual"
    assert body["size_bytes"] > 0
    key = body["storage_key"]
    assert key.startswith("backups/default/")

    backend = get_storage_backend()
    assert backend.exists(key)

    payload = read_backup(backend, key)
    assert payload["format"] == "agent-platform-backup"
    assert payload["tenant_id"] == "default"
    assert payload["counts"]["skills"] == 1

    # 存下来的那份能原样导回去，数据一致
    imported = client.post(
        "/api/v1/backup/import",
        content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert imported.status_code == 200, imported.text
    result = imported.json()
    assert result["created"]["agents"] == 1
    assert result["created"]["memories"] == 1
    # 同名技能跳过，不覆盖线上正在用的那份
    assert result["skipped"]["skills"] == 1


# ---------------------------------------------------------------------------
# 2. 远端 WebDAV 镜像可写可读
# ---------------------------------------------------------------------------


def test_snapshot_is_mirrored_to_the_remote_webdav(
    client, agent, fake_webdav, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "storage_backend", "webdav")
    monkeypatch.setattr(settings, "storage_webdav_url", fake_webdav.base_url)
    monkeypatch.setattr(settings, "storage_webdav_username", "user")
    monkeypatch.setattr(settings, "storage_webdav_password", "secret")
    monkeypatch.setattr(settings, "storage_webdav_cache_dir", str(tmp_path / "cache"))

    response = client.post("/api/v1/backup/snapshot")
    assert response.status_code == 200, response.text
    key = response.json()["storage_key"]

    # 远端确实收到了这个对象
    puts = [path for method, path in fake_webdav.calls if method == "PUT"]
    assert any(path.endswith(key.rsplit("/", 1)[-1]) for path in puts)

    backend = get_storage_backend()
    assert backend.exists(key)
    # 从远端读回来：materialize 会先把对象下载到受控缓存目录
    payload = read_backup(backend, key)
    assert payload["format"] == "agent-platform-backup"
    assert payload["tenant_id"] == "default"


# ---------------------------------------------------------------------------
# 3. 按 cron 表达式触发
# ---------------------------------------------------------------------------


def test_scheduler_triggers_on_the_cron_expression(client, agent, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "backup_schedule_enabled", True)
    monkeypatch.setattr(settings, "backup_schedule_cron", "30 3 * * *")

    # 不在这一分钟 → 不跑
    assert asyncio.run(run_due_backups(now=_at("2026-01-01 03:29"))) == []
    # 命中 → 跑
    assert asyncio.run(run_due_backups(now=_at("2026-01-01 03:30"))) == ["default"]
    # 同一分钟再跑一次 → 不重复备份
    assert asyncio.run(run_due_backups(now=_at("2026-01-01 03:30"))) == []

    backend = get_storage_backend()
    assert len(list_backup_keys(backend, "default")) == 1

    with SessionLocal() as db:
        rows = db.scalars(select(BackupRun)).all()
    assert len(rows) == 1
    assert rows[0].trigger == TRIGGER_SCHEDULED
    assert rows[0].status == STATUS_SUCCEEDED
    assert rows[0].storage_key


# ---------------------------------------------------------------------------
# 4. 保留份数生效
# ---------------------------------------------------------------------------


def test_retention_keeps_only_the_latest_backups(client, agent, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "backup_retention", 2)

    for _ in range(4):
        with SessionLocal() as db:
            perform_backup(db, "default", trigger=TRIGGER_SCHEDULED)

    backend = get_storage_backend()
    keys = list_backup_keys(backend, "default")
    assert len(keys) == 2


def test_retention_zero_keeps_everything(client, agent, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "backup_retention", 0)

    for _ in range(3):
        with SessionLocal() as db:
            perform_backup(db, "default", trigger=TRIGGER_SCHEDULED)

    backend = get_storage_backend()
    assert len(list_backup_keys(backend, "default")) == 3


# ---------------------------------------------------------------------------
# 5. 失败写审计，且不中断后续调度
# ---------------------------------------------------------------------------


def test_failed_backup_is_audited_and_does_not_stop_other_tenants(
    client, agent, tenant_key, tmp_path, monkeypatch
):
    _use_local_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "backup_schedule_enabled", True)
    monkeypatch.setattr(settings, "backup_schedule_cron", "* * * * *")
    # 一个排在前面、且导出必失败的租户
    fail_key = tenant_key("aaa-fail")

    original = backup_scheduler.export_tenant

    def flaky_export(db):
        if current_tenant() == "aaa-fail":
            raise RuntimeError("模拟导出失败")
        return original(db)

    monkeypatch.setattr(backup_scheduler, "export_tenant", flaky_export)

    attempted = asyncio.run(run_due_backups(now=_at("2026-01-01 03:30")))
    # 失败的租户排前面，但它没有中断后面的租户
    assert attempted == ["aaa-fail", "default"]

    with SessionLocal() as db:
        # 显式跨租户读：ORM 的租户过滤默认只看得到当前租户。
        rows = db.scalars(
            select(BackupRun)
            .where(BackupRun.tenant_id == "aaa-fail")
            .execution_options(include_all_tenants=True)
        ).all()
    assert len(rows) == 1
    assert rows[0].status == STATUS_FAILED
    assert "模拟导出失败" in rows[0].error
    assert rows[0].storage_key is None

    # 失败要写审计（审计按租户隔离，用失败租户自己的凭据查）
    logs = client.get(
        "/api/v1/audit-logs",
        params={"action": "backup.failed"},
        headers=H(fail_key),
    ).json()
    assert logs["total"] == 1
    assert "模拟导出失败" in (logs["items"][0]["detail"] or {}).get("error", "")

    # 另一个租户照样备份成功
    with SessionLocal() as db:
        ok_rows = db.scalars(select(BackupRun).where(BackupRun.tenant_id == "default")).all()
    assert len(ok_rows) == 1
    assert ok_rows[0].status == STATUS_SUCCEEDED


def test_backup_failure_is_reported_by_the_api(client, agent, tmp_path, monkeypatch):
    """存储后端配错时，接口要明确报错，而不是假装成功。"""
    _use_local_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "storage_backend", "webdav")
    monkeypatch.setattr(settings, "storage_webdav_url", "")

    response = client.post("/api/v1/backup/snapshot")
    assert response.status_code == 500
    assert "备份失败" in response.json()["error"]["message"]

    # 失败也要留下执行记录
    runs = client.get("/api/v1/backup/runs").json()
    assert runs["total"] == 1
    assert runs["items"][0]["status"] == STATUS_FAILED
    assert runs["items"][0]["error"]


# ---------------------------------------------------------------------------
# 6. 默认关闭时现有行为不变
# ---------------------------------------------------------------------------


def test_schedule_is_disabled_by_default(client, agent, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    assert settings.backup_schedule_enabled is False

    # 默认关：调度不跑，也不产生任何备份记录
    assert asyncio.run(run_due_backups(now=_at("2026-01-01 03:30"))) == []
    with SessionLocal() as db:
        assert db.scalars(select(BackupRun)).all() == []

    # 手动导出的行为不变：照旧返回 JSON 附件，且不写备份记录
    response = client.get("/api/v1/backup/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    with SessionLocal() as db:
        assert db.scalars(select(BackupRun)).all() == []


# ---------------------------------------------------------------------------
# 租户隔离与权限
# ---------------------------------------------------------------------------


def test_backup_runs_are_tenant_scoped(client, agent, tenant_key, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    run_id = client.post("/api/v1/backup/snapshot").json()["id"]

    other = tenant_key("tenant-b")
    # 别的租户看不到记录
    assert client.get("/api/v1/backup/runs", headers=H(other)).json()["total"] == 0
    # 直接按 id 取 → 404
    assert client.get(f"/api/v1/backup/runs/{run_id}", headers=H(other)).status_code == 404
    # 存储里的备份也按租户分目录
    assert client.get("/api/v1/backup/files", headers=H(other)).json()["total"] == 0


def test_snapshot_requires_permission(client, agent, make_key, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    viewer = make_key("viewer")
    response = client.post("/api/v1/backup/snapshot", headers=H(viewer))
    assert response.status_code == 403


def test_backup_run_is_readable_by_its_tenant(client, agent, tmp_path, monkeypatch):
    _use_local_storage(tmp_path, monkeypatch)
    run_id = client.post("/api/v1/backup/snapshot").json()["id"]
    response = client.get(f"/api/v1/backup/runs/{run_id}")
    assert response.status_code == 200
    assert response.json()["id"] == run_id
    assert response.json()["tenant_id"] == "default"


def test_unknown_run_id_is_404(client, agent):
    assert client.get("/api/v1/backup/runs/does-not-exist").status_code == 404


@pytest.mark.parametrize("expression", ["", "不是 cron"])
def test_invalid_cron_expression_does_not_crash_the_tick(
    client, agent, tmp_path, monkeypatch, expression
):
    _use_local_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "backup_schedule_enabled", True)
    monkeypatch.setattr(settings, "backup_schedule_cron", expression)
    assert asyncio.run(run_due_backups(now=_at("2026-01-01 03:30"))) == []


# ---------------------------------------------------------------------------
# 调度状态接口（界面只读展示用）
# ---------------------------------------------------------------------------


def test_schedule_endpoint_reports_default_state(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "backup_schedule_enabled", False)
    monkeypatch.setattr(settings, "backup_schedule_cron", "0 3 * * *")
    monkeypatch.setattr(settings, "backup_retention", 7)
    monkeypatch.setattr(settings, "storage_backend", "local")

    response = client.get("/api/v1/backup/schedule")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is False
    assert body["cron"] == "0 3 * * *"
    assert body["cron_valid"] is True
    assert body["retention"] == 7
    assert body["storage_backend"] == "local"
    assert body["remote"] is False


def test_schedule_endpoint_computes_the_next_run(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "backup_schedule_enabled", True)
    monkeypatch.setattr(settings, "backup_schedule_cron", "0 3 * * *")

    body = client.get("/api/v1/backup/schedule").json()
    assert body["enabled"] is True
    assert body["next_run_at"] is not None
    next_run = datetime.fromisoformat(body["next_run_at"])
    assert next_run.tzinfo is not None
    # 每天 03:00（UTC）：下一次一定在 24 小时内
    assert 0 <= (next_run - datetime.now(UTC)).total_seconds() <= 24 * 3600


def test_schedule_endpoint_flags_an_invalid_expression(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "backup_schedule_enabled", True)
    monkeypatch.setattr(settings, "backup_schedule_cron", "不是 cron")

    body = client.get("/api/v1/backup/schedule").json()
    assert body["cron_valid"] is False
    assert body["next_run_at"] is None


def test_schedule_endpoint_requires_read_permission(client, agent, make_key):
    # viewer 有 read：可以看状态
    viewer = make_key("viewer")
    assert client.get("/api/v1/backup/schedule", headers=H(viewer)).status_code == 200
    # 未认证 → 401
    assert client.get("/api/v1/backup/schedule", headers=H("invalid")).status_code == 401
