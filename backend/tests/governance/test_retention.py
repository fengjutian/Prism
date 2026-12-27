"""数据留存策略（FR-7）：默认全关、到期清理、审计先于删除。"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import AuditLog, KnowledgeDocument, NetworkEgressEvent, now_utc
from app.services.governance import retention


def _set_policy(client, data_class: str, days: int, enabled: bool = True) -> dict:
    response = client.put(
        f"/api/v1/retention/policies/{data_class}",
        json={"days": days, "enabled": enabled},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_base(client) -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": "留存库"})
    assert response.status_code == 201, response.text
    return response.json()


def _create_document(client, base_id: str, name: str = "文档") -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents",
        json={"name": name, "content": f"{name}的正文"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _backdate(document_id: str, days: int) -> None:
    with SessionLocal() as db:
        row = db.get(KnowledgeDocument, document_id)
        assert row is not None
        row.created_at = now_utc() - timedelta(days=days)
        db.commit()


def test_policies_default_to_disabled(client):
    response = client.get("/api/v1/retention/policies")
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert {item["data_class"] for item in items} == set(retention.CLASSES)
    assert all(item["days"] == 0 and item["enabled"] is False for item in items)


def test_update_policy_requires_policy_permission(client, make_key):
    response = client.put(
        "/api/v1/retention/policies/document",
        json={"days": 30, "enabled": True},
        headers={"Authorization": f"Bearer {make_key('developer')}"},
    )
    assert response.status_code == 403


def test_update_policy_is_audited(client):
    body = _set_policy(client, "document", 30)
    assert body["data_class"] == "document"
    assert body["label"] == "知识库文档"
    assert body["days"] == 30
    assert body["enabled"] is True

    with SessionLocal() as db:
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "retention.policy.update"))
    assert entry is not None
    assert entry.detail == {"data_class": "document", "days": 30, "enabled": True}


def test_unknown_class_is_422(client):
    response = client.put("/api/v1/retention/policies/unknown", json={"days": 30, "enabled": True})
    assert response.status_code == 422


def test_negative_days_rejected(client):
    response = client.put("/api/v1/retention/policies/document", json={"days": -1, "enabled": True})
    assert response.status_code == 422


def test_purge_expired_network_events_uses_dedicated_setting(client, monkeypatch):
    monkeypatch.setattr(settings, "network_event_retention_days", 30)
    with SessionLocal() as db:
        db.add(NetworkEgressEvent(host="old.example", created_at=now_utc() - timedelta(days=60)))
        db.add(NetworkEgressEvent(host="new.example", created_at=now_utc()))
        db.commit()

    with SessionLocal() as db:
        deleted = retention.purge_expired_network_events(db)
        db.commit()

    assert deleted == 1
    with SessionLocal() as db:
        hosts = [row.host for row in db.scalars(select(NetworkEgressEvent)).all()]
    assert hosts == ["new.example"]


def test_purge_removes_expired_documents_only(client):
    base = _create_base(client)
    old = _create_document(client, base["id"], "去年的文档")
    fresh = _create_document(client, base["id"], "刚上传的文档")
    _set_policy(client, "document", 30)
    _backdate(old["id"], 90)

    with SessionLocal() as db:
        counts = retention.purge_tenant(db)
        db.commit()
    assert counts == {"document": 1}

    with SessionLocal() as db:
        assert db.get(KnowledgeDocument, old["id"]) is None
        assert db.get(KnowledgeDocument, fresh["id"]) is not None
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "data.delete"))
    assert entry is not None
    assert entry.detail["data_class"] == "document"
    assert entry.detail["count"] == 1
    assert entry.detail["ids"] == [old["id"]]


def test_purge_skips_disabled_policy(client):
    base = _create_base(client)
    document = _create_document(client, base["id"])
    _backdate(document["id"], 90)
    _set_policy(client, "document", 0, enabled=True)

    with SessionLocal() as db:
        assert retention.purge_tenant(db) == {}
        db.commit()
    with SessionLocal() as db:
        assert db.get(KnowledgeDocument, document["id"]) is not None


def test_purge_is_idempotent(client):
    base = _create_base(client)
    document = _create_document(client, base["id"])
    _backdate(document["id"], 90)
    _set_policy(client, "document", 1)

    with SessionLocal() as db:
        assert retention.purge_tenant(db) == {"document": 1}
        db.commit()
    with SessionLocal() as db:
        assert retention.purge_tenant(db) == {}
        db.commit()


def test_purge_respects_batch_limit(client, monkeypatch):
    base = _create_base(client)
    for index in range(3):
        document = _create_document(client, base["id"], f"旧文档{index}")
        _backdate(document["id"], 90)
    _set_policy(client, "document", 30)
    monkeypatch.setattr(settings, "retention_batch_limit", 2)

    with SessionLocal() as db:
        assert retention.purge_tenant(db) == {"document": 2}
        db.commit()


def test_policy_rejects_excessive_days(client):
    response = client.put("/api/v1/retention/policies/document", json={"days": 9999, "enabled": True})
    assert response.status_code == 422


@pytest.mark.parametrize("data_class", list(retention.CLASSES))
def test_each_class_has_a_label(client, data_class):
    """新增类别必须同时有清理逻辑与展示名，否则策略表会变成空话。"""
    assert retention.LABELS[data_class]
