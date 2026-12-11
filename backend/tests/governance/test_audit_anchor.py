"""审计哈希链的外部锚定。"""

from __future__ import annotations

import json

from sqlalchemy import text

from app.core.config import settings
from app.db.session import engine


def _some_audit(client, count: int = 2) -> None:
    for index in range(count):
        assert client.post("/api/v1/agents", json={"name": f"anchor-{index}"}).status_code == 201


def test_anchor_writes_external_file_and_is_idempotent(client, tmp_path, monkeypatch):
    anchor_file = tmp_path / "anchors.log"
    monkeypatch.setattr(settings, "audit_anchor_backend", "file")
    monkeypatch.setattr(settings, "audit_anchor_path", str(anchor_file))

    _some_audit(client)
    first = client.post("/api/v1/audit-logs/anchor")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["status"] == "published"
    assert body["backend"] == "file"
    assert body["seq"] >= 1

    lines = anchor_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["seq"] == body["seq"]
    assert record["entry_hash"] == body["entry_hash"]

    # 锚定本身也会写一条 audit.anchor，链头随之前进：
    # 所以再锚一次会锚到新链头，而不是重复锚同一个头。
    second = client.post("/api/v1/audit-logs/anchor")
    assert second.status_code == 201
    assert second.json()["id"] != body["id"]
    assert second.json()["seq"] > body["seq"]
    assert len(anchor_file.read_text(encoding="utf-8").strip().splitlines()) == 2

    listed = client.get("/api/v1/audit-logs/anchors")
    assert listed.status_code == 200
    assert len(listed.json()) == 2


def test_verify_reports_anchor_metadata(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "audit_anchor_backend", "db")
    _some_audit(client)
    assert client.post("/api/v1/audit-logs/anchor").status_code == 201

    result = client.get("/api/v1/audit-logs/verify")
    assert result.status_code == 200
    body = result.json()
    assert body["valid"] is True
    assert body["anchors_valid"] is True
    assert body["anchor_count"] == 1
    assert body["anchored_seq"] is not None


def test_deleted_anchor_target_is_detected(client, monkeypatch):
    monkeypatch.setattr(settings, "audit_anchor_backend", "db")
    _some_audit(client, 3)
    anchor = client.post("/api/v1/audit-logs/anchor").json()

    # 直接走 SQL 绕过只追加的 ORM 钩子，模拟「有库写权限的人删记录」
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM audit_logs WHERE seq = :seq"), {"seq": anchor["seq"]})

    result = client.get("/api/v1/audit-logs/verify").json()
    assert result["valid"] is False
    assert result["anchors_valid"] is False
    assert result["anchor_broken_at"] == anchor["seq"]


def test_tampered_anchor_row_is_detected(client, monkeypatch):
    monkeypatch.setattr(settings, "audit_anchor_backend", "db")
    _some_audit(client, 2)
    assert client.post("/api/v1/audit-logs/anchor").status_code == 201

    with engine.begin() as connection:
        connection.execute(text("UPDATE audit_anchors SET entry_hash = :hash"), {"hash": "0" * 64})

    result = client.get("/api/v1/audit-logs/verify").json()
    assert result["valid"] is False
    assert result["anchors_valid"] is False
    assert "anchor_hash" in (result.get("reason") or "") or result["anchor_broken_at"] is not None


def test_anchor_requires_write_policy(client, make_key):
    viewer = make_key("viewer")
    response = client.post("/api/v1/audit-logs/anchor", headers={"Authorization": f"Bearer {viewer}"})
    assert response.status_code == 403


def test_anchor_refuses_chain_head_without_entry_hash(client, monkeypatch):
    """链头 entry_hash 被改成 NULL 时拒绝锚定。

    查询已经过滤了 `seq IS NOT NULL`，所以「seq 有值、entry_hash 为空」是唯一能
    走进去的坏数据形态。此时若照常锚定，`compute_anchor_hash` 会拿 None 算出一个
    「合法但错误」的哈希——链从此悄无声息地断掉，而且事后看不出是哪一次锚定坏的。
    """
    monkeypatch.setattr(settings, "audit_anchor_backend", "db")
    _some_audit(client, 2)

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE audit_logs SET entry_hash = NULL WHERE seq = (SELECT MAX(seq) FROM audit_logs)")
        )

    response = client.post("/api/v1/audit-logs/anchor")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


def test_http_backend_failure_marks_failed_then_flush(client, monkeypatch):
    """外部端点不可达时只标 failed，不阻塞审计写入。"""
    monkeypatch.setattr(settings, "audit_anchor_backend", "http")
    monkeypatch.setattr(settings, "audit_anchor_url", "http://127.0.0.1:9/anchor")
    monkeypatch.setattr(settings, "audit_anchor_http_timeout_seconds", 0.2)

    _some_audit(client)
    body = client.post("/api/v1/audit-logs/anchor").json()
    assert body["status"] == "failed"
    assert body["error"]

    # 审计本身仍然可校验
    result = client.get("/api/v1/audit-logs/verify").json()
    assert result["checked"] >= 1
    assert result["anchors_pending"] == 1
