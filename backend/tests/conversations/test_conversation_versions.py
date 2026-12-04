"""会话历史版本化：自动存版、手动存版、按快照恢复与租户/权限边界。"""

from __future__ import annotations

from datetime import timedelta

from app.db.session import SessionLocal
from app.models.entities import Conversation, Message, now_utc

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


def _seed(conversation_id: str, count: int = 2) -> None:
    with SessionLocal() as db:
        for index in range(count):
            db.add(
                Message(
                    conversation_id=conversation_id,
                    role="user" if index % 2 == 0 else "assistant",
                    content=f"历史消息 {index}",
                    created_at=now_utc() + timedelta(microseconds=index),
                )
            )
        db.commit()


def _versions(client, conversation_id: str, headers: dict | None = None):
    return client.get(f"/api/v1/conversations/{conversation_id}/versions", headers=headers)


def test_manual_snapshot_and_list(client, conversation):
    _seed(conversation["id"], 2)
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/versions",
        json={"label": "里程碑"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["version"] == 1
    assert body["message_count"] == 2
    assert body["source"] == "manual"
    assert body["label"] == "里程碑"

    listing = _versions(client, conversation["id"])
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 1
    assert items[0]["version"] == 1


def test_version_detail_returns_the_snapshot(client, conversation):
    _seed(conversation["id"], 2)
    client.post(f"/api/v1/conversations/{conversation['id']}/versions", json={})
    detail = client.get(f"/api/v1/conversations/{conversation['id']}/versions/1")
    assert detail.status_code == 200
    body = detail.json()
    assert [item["content"] for item in body["snapshot"]] == ["历史消息 0", "历史消息 1"]
    assert body["snapshot"][0]["role"] == "user"


def test_restore_creates_a_new_conversation_and_keeps_the_original(client, conversation):
    _seed(conversation["id"], 2)
    client.post(f"/api/v1/conversations/{conversation['id']}/versions", json={})

    _seed(conversation["id"], 2)
    with SessionLocal() as db:
        assert len(db.query(Message).filter_by(conversation_id=conversation["id"]).all()) == 4

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/versions/1/restore",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message_count"] == 2
    assert body["restored_from"] == conversation["id"]
    assert body["conversation"]["id"] != conversation["id"]
    assert "恢复" in body["conversation"]["title"]

    with SessionLocal() as db:
        original = db.get(Conversation, conversation["id"])
        assert original is not None
        # 原会话一条消息都没少
        assert len(db.query(Message).filter_by(conversation_id=original.id).all()) == 4
        restored = db.get(Conversation, body["conversation"]["id"])
        assert restored is not None
        contents = [
            row.content
            for row in db.query(Message)
            .filter_by(conversation_id=restored.id)
            .order_by(Message.created_at, Message.id)
            .all()
        ]
        assert contents == ["历史消息 0", "历史消息 1"]


def test_assistant_turn_creates_an_automatic_version(client, conversation):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )
    assert response.status_code in (200, 201), response.text

    items = _versions(client, conversation["id"]).json()["items"]
    assert len(items) == 1
    assert items[0]["source"] == "auto"
    assert items[0]["message_count"] == 2


def test_restore_requires_write_permission(client, conversation, make_key):
    _seed(conversation["id"], 2)
    client.post(f"/api/v1/conversations/{conversation['id']}/versions", json={})
    viewer = make_key("viewer")
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/versions/1/restore",
        headers=H(viewer),
    )
    assert response.status_code == 403


def test_versions_are_tenant_scoped(client, conversation, tenant_key):
    _seed(conversation["id"], 2)
    client.post(f"/api/v1/conversations/{conversation['id']}/versions", json={})
    other = tenant_key("tenant-b")
    response = client.get(
        f"/api/v1/conversations/{conversation['id']}/versions", headers=H(other),
    )
    assert response.status_code == 404


def test_missing_version_is_404(client, conversation):
    assert (
        client.get(f"/api/v1/conversations/{conversation['id']}/versions/99").status_code == 404
    )


def test_fork_still_copies_message_fields_verbatim(client, conversation):
    """抽公共函数后分叉行为必须不变：role / content / created_at 逐字段一致。"""
    _seed(conversation["id"], 3)

    response = client.post(f"/api/v1/conversations/{conversation['id']}/fork", json={})
    assert response.status_code == 201, response.text
    fork_id = response.json()["conversation"]["id"]

    with SessionLocal() as db:
        source = (
            db.query(Message)
            .filter_by(conversation_id=conversation["id"])
            .order_by(Message.created_at, Message.id)
            .all()
        )
        copied = (
            db.query(Message)
            .filter_by(conversation_id=fork_id)
            .order_by(Message.created_at, Message.id)
            .all()
        )

    assert len(copied) == len(source) == 3
    for original, clone in zip(source, copied, strict=True):
        assert clone.role == original.role
        assert clone.content == original.content
        assert clone.created_at == original.created_at
