"""数据分级（L1–L4）的语义与落地位置。

覆盖三件事：

1. **级别原语**：非法值不静默降级、取严不取松、开关关闭时等价于现状；
2. **继承**：知识库 → 文档（含上传路径与产物索引路径）；
3. **判定**：成员可读上限过滤列表、外发矩阵按「目的地 × 级别」拒绝。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import Principal
from app.db.session import SessionLocal
from app.models.entities import AuditLog
from app.services.governance import abac, data_egress, sensitivity


@pytest.fixture
def strict_mode(monkeypatch):
    """打开分级总开关（默认关，关闭时一切按 L1 处理）。"""
    monkeypatch.setattr(settings, "sensitivity_enabled", True)
    return True


# ---------------------------------------------------------------------------
# 级别原语
# ---------------------------------------------------------------------------


def test_unknown_level_is_rejected_not_downgraded():
    with pytest.raises(AppError):
        sensitivity.normalize("L9")
    with pytest.raises(AppError):
        sensitivity.normalize("secret")


def test_max_level_takes_strictest():
    assert sensitivity.max_level("L1", "L3", "L2") == "L3"
    assert sensitivity.max_level(None, "", "L4") == "L4"
    assert sensitivity.max_level() == "L1"


def test_switch_off_means_everything_is_l1(monkeypatch):
    monkeypatch.setattr(settings, "sensitivity_enabled", False)
    assert sensitivity.effective("L4") == "L1"
    assert sensitivity.exceeds("L4", "L1") is False  # 关闭时上限不生效
    sensitivity.require_within("L4", "L1")  # 不抛


def test_switch_on_enforces_ceiling(strict_mode):
    assert sensitivity.exceeds("L3", "L2") is True
    with pytest.raises(AppError) as excinfo:
        sensitivity.require_within("L3", "L2")
    assert excinfo.value.status_code == 403


# ---------------------------------------------------------------------------
# 继承
# ---------------------------------------------------------------------------


def _create_base(client, level: str, name: str = "机密库") -> dict:
    response = client.post(
        "/api/v1/knowledge-bases", json={"name": name, "sensitivity": level}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_document(client, base_id: str, name: str = "文档", **extra) -> dict:
    payload = {"name": name, "content": f"{name}的正文内容，用于切块。", **extra}
    response = client.post(f"/api/v1/knowledge-bases/{base_id}/documents", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_document_inherits_knowledge_base_level(client):
    base = _create_base(client, "L3")
    assert base["sensitivity"] == "L3"

    document = _add_document(client, base["id"])
    assert document["sensitivity"] == "L3"
    assert document["sensitivity_source"] == "inherited"


def test_document_explicit_level_is_marked_manual(client):
    base = _create_base(client, "L3")
    document = _add_document(client, base["id"], sensitivity="L4")
    assert document["sensitivity"] == "L4"
    assert document["sensitivity_source"] == "manual"


def test_invalid_level_is_422(client):
    response = client.post(
        "/api/v1/knowledge-bases", json={"name": "x", "sensitivity": "L9"}
    )
    assert response.status_code == 422, response.text


def test_downgrade_writes_audit_with_reason(client):
    base = _create_base(client, "L3")
    response = client.patch(
        f"/api/v1/knowledge-bases/{base['id']}", json={"sensitivity": "L1"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["sensitivity"] == "L1"

    with SessionLocal() as db:
        entry = db.scalar(
            select(AuditLog).where(AuditLog.action == "sensitivity.downgrade")
        )
    assert entry is not None
    assert entry.detail["from"] == "L3"
    assert entry.detail["to"] == "L1"


def test_agent_cap_persists(client):
    response = client.post(
        "/api/v1/agents", json={"name": "受限 Agent", "sensitivity_cap": "L2"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["sensitivity_cap"] == "L2"


# ---------------------------------------------------------------------------
# 判定：成员上限与外发矩阵
# ---------------------------------------------------------------------------


class _Resource:
    """只带判定需要的属性，避免为一条规则造一整个 ORM 对象。"""

    def __init__(self, level: str, resource_id: str = "r1") -> None:
        self.id = resource_id
        self.sensitivity = level
        self.owner_id = "someone"
        self.labels: dict = {}


def test_member_cap_filters_list(strict_mode, monkeypatch):
    principal = Principal(key_id="key-1", name="dev", role="developer")
    monkeypatch.setattr(abac, "member_sensitivity_limit", lambda db, p: "L2")

    with SessionLocal() as db:
        visible = abac.visible(
            db,
            principal,
            action="read",
            resource_type="artifact",
            items=[_Resource("L1", "a"), _Resource("L3", "b"), _Resource("L4", "c")],
        )
    assert [item.id for item in visible] == ["a"]


def test_member_cap_denies_single_resource(strict_mode, monkeypatch):
    principal = Principal(key_id="key-1", name="dev", role="developer")
    monkeypatch.setattr(abac, "member_sensitivity_limit", lambda db, p: "L2")

    decision = abac.decide(
        None, principal, action="read", resource_type="artifact",
        resource=_Resource("L3"),
    )
    assert decision.allowed is False
    assert "上限" in decision.reason


def test_egress_matrix_denies_by_level(monkeypatch):
    monkeypatch.setattr(settings, "data_egress_enabled", True)
    monkeypatch.setattr(settings, "sensitivity_enabled", True)
    monkeypatch.setattr(
        settings,
        "data_egress_allowlist",
        {
            "default": [
                # 旧格式：等价于「不限级别」，升级不能把存量配置变成全量拒绝。
                "model:https://legacy.example.com/v1/chat/completions",
                {
                    "target": "model:https://api.example.com/v1/chat/completions",
                    "max_sensitivity": "L2",
                },
            ]
        },
    )

    data_egress.check_destination(
        "model", "https://legacy.example.com/v1/chat/completions", "L4"
    )
    data_egress.check_destination(
        "model", "https://api.example.com/v1/chat/completions", "L2"
    )

    with pytest.raises(AppError) as excinfo:
        data_egress.check_destination(
            "model", "https://api.example.com/v1/chat/completions", "L3"
        )
    assert excinfo.value.status_code == 403
    # 错误信息里只有级别，没有负载内容。
    assert "L3" in excinfo.value.message

    with SessionLocal() as db:
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "egress.deny"))
    assert entry is not None
    assert entry.detail["sensitivity"] == "L3"


def test_egress_unknown_destination_still_denied(monkeypatch):
    """分级不能放松原有的目的地白名单：未列出的目的地照样拒绝。"""
    monkeypatch.setattr(settings, "data_egress_enabled", True)
    monkeypatch.setattr(settings, "data_egress_allowlist", {"default": []})

    with pytest.raises(AppError):
        data_egress.check_destination("model", "https://evil.example.com/v1", "L1")


# ---------------------------------------------------------------------------
# 上下文注入与运行级别
# ---------------------------------------------------------------------------


def test_knowledge_block_reports_strictest_level(client):
    """会话注入的知识片段要带上级别，否则运行级别永远是 L1。"""
    from app.services.conversations.conversation_knowledge import build_knowledge_block

    base = _create_base(client, "L3")
    _add_document(client, base["id"], name="预算说明")

    with SessionLocal() as db:
        block = build_knowledge_block(
            db, knowledge_base_ids=[base["id"]], agent_id="any-agent", query="预算说明"
        )
    assert block.sensitivity == "L3"


def test_memory_block_carries_level(client, agent):
    """长期记忆会被注入每一次运行，级别必须跟着一起回来。"""
    from app.services.memory_store.memory import retrieve_block

    response = client.post(
        "/api/v1/memories",
        json={"content": "并购项目代号是蓝鲸", "agent_id": agent["id"], "sensitivity": "L3"},
    )
    assert response.status_code == 201, response.text

    with SessionLocal() as db:
        block = retrieve_block(db, "蓝鲸", agent_id=agent["id"], limit=5)
    assert "蓝鲸" in block.text
    assert block.sensitivity == "L3"


def test_agent_cap_blocks_stricter_data(strict_mode):
    sensitivity.ensure_agent_cap("L4", "L4")
    with pytest.raises(AppError) as excinfo:
        sensitivity.ensure_agent_cap("L1", "L3")
    assert excinfo.value.status_code == 403


def test_cap_check_is_noop_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "sensitivity_enabled", False)
    sensitivity.ensure_agent_cap("L1", "L4")  # 不抛


# ---------------------------------------------------------------------------
# 下载管控（FR-6）
# ---------------------------------------------------------------------------


def _download_audit(action: str = "artifact.download"):
    with SessionLocal() as db:
        return db.scalar(select(AuditLog).where(AuditLog.action == action))


def test_l4_download_is_blocked_by_default(strict_mode):
    with SessionLocal() as db, pytest.raises(AppError) as excinfo:
        sensitivity.guard_download(
            db, resource_type="artifact", resource_id="a1", level="L4"
        )
    assert excinfo.value.status_code == 403
    assert "绝密" in excinfo.value.message

    entry = _download_audit()
    assert entry is not None and entry.decision == "deny"
    assert entry.detail["sensitivity"] == "L4"


def test_l4_download_allowed_when_enabled(strict_mode, monkeypatch):
    monkeypatch.setattr(settings, "sensitivity_l4_download", True)
    with SessionLocal() as db:
        level = sensitivity.guard_download(
            db, resource_type="artifact", resource_id="a2", level="L4"
        )
    assert level == "L4"
    entry = _download_audit()
    assert entry is not None and entry.decision == "allow"


def test_l3_download_writes_allow_audit(strict_mode):
    with SessionLocal() as db:
        level = sensitivity.guard_download(
            db, resource_type="artifact", resource_id="a3", level="L3"
        )
    assert level == "L3"
    entry = _download_audit()
    assert entry is not None and entry.decision == "allow"
    # 审计只记元数据，不记文件内容。
    assert "content" not in entry.detail


def test_l1_download_is_silent(strict_mode):
    with SessionLocal() as db:
        sensitivity.guard_download(db, resource_type="artifact", resource_id="a4", level="L1")
    assert _download_audit() is None  # 公开数据不写下载审计


def test_download_guard_noop_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "sensitivity_enabled", False)
    monkeypatch.setattr(settings, "sensitivity_l4_download", False)
    with SessionLocal() as db:
        assert sensitivity.guard_download(
            db, resource_type="artifact", resource_id="a5", level="L4"
        ) == "L1"


# ---------------------------------------------------------------------------
# 配置接口
# ---------------------------------------------------------------------------


def test_settings_endpoint_lists_levels(client):
    response = client.get("/api/v1/confidentiality/settings")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["code"] for item in body["levels"]] == ["L1", "L2", "L3", "L4"]
    assert body["default_sensitivity"] == "L1"
    assert body["sources"]["sensitivity_enabled"] in {"env", "tenant", "default"}


def test_settings_write_requires_runtime_settings(client, monkeypatch):
    """运行时配置没开时明确 404，而不是写进去却不生效。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", False)
    response = client.put(
        "/api/v1/confidentiality/settings", json={"enabled": True}
    )
    assert response.status_code == 404, response.text


def _capped_member_key(level: str) -> str:
    """建一把 developer 密钥，并把它的可读上限压到 `level`。"""
    from app.services.identity.api_keys import ApiKeyService
    from app.services.identity.tenants import create_membership

    with SessionLocal() as db:
        record, raw = ApiKeyService(db).create(name="capped", role="developer")
        create_membership(db, subject=record.id, role="developer", max_sensitivity=level)
        db.commit()
    return raw


def test_member_cap_hides_high_level_knowledge_base(client, strict_mode):
    """上限 L2 的成员：列表里看不到 L3 库，详情直接 403。"""
    base = _create_base(client, "L3")
    raw = _capped_member_key("L2")
    headers = {"Authorization": f"Bearer {raw}"}

    listing = client.get("/api/v1/knowledge-bases", headers=headers)
    assert listing.status_code == 200, listing.text
    assert all(item["id"] != base["id"] for item in listing.json()["items"])

    detail = client.get(f"/api/v1/knowledge-bases/{base['id']}", headers=headers)
    assert detail.status_code == 403, detail.text
    assert "上限" in detail.json()["error"]["message"]


def test_member_cap_does_not_hide_low_level(client, strict_mode):
    base = _create_base(client, "L1")
    raw = _capped_member_key("L2")
    detail = client.get(
        f"/api/v1/knowledge-bases/{base['id']}",
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert detail.status_code == 200, detail.text


# ---------------------------------------------------------------------------
# 数据流向报表（FR-8 聚合）
# ---------------------------------------------------------------------------


def test_flow_report_aggregates_by_level_and_action(client, strict_mode, monkeypatch):
    monkeypatch.setattr(settings, "data_egress_enabled", True)
    monkeypatch.setattr(
        settings,
        "data_egress_allowlist",
        {"default": [{"target": "model:https://api.x/v1", "max_sensitivity": "L2"}]},
    )
    # 一次 L3 外发被拒
    with pytest.raises(AppError):
        data_egress.check_destination("model", "https://api.x/v1", "L3")
    # 一次 L3 下载放行
    with SessionLocal() as db:
        sensitivity.guard_download(db, resource_type="artifact", resource_id="a1", level="L3")

    response = client.get("/api/v1/confidentiality/flow-report?days=7")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["days"] == 7
    assert body["totals"] == {"allow": 1, "deny": 1}

    by_level = {item["level"]: item for item in body["by_level"]}
    assert by_level["L3"] == {"level": "L3", "allow": 1, "deny": 1}
    assert by_level["L1"] == {"level": "L1", "allow": 0, "deny": 0}

    by_action = {item["action"]: item for item in body["by_action"]}
    assert by_action["egress.deny"]["deny"] == 1
    assert by_action["artifact.download"]["allow"] == 1

    by_destination = {item["target"]: item for item in body["by_destination"]}
    assert by_destination["model:https://api.x/v1"] == {
        "target": "model:https://api.x/v1", "allow": 0, "deny": 1,
    }


def test_flow_report_requires_policy_permission(client, make_key):
    response = client.get(
        "/api/v1/confidentiality/flow-report",
        headers={"Authorization": f"Bearer {make_key('developer')}"},
    )
    assert response.status_code == 403

def test_document_level_is_editable_and_audited(client):
    """文档级打标不能只在创建时能设：标错了必须能改，且改级别要留痕。"""
    base = _create_base(client, "L3")
    document = _add_document(client, base["id"])
    assert document["sensitivity"] == "L3"

    response = client.patch(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/metadata",
        json={"sensitivity": "L2"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sensitivity"] == "L2"
    assert body["sensitivity_source"] == "manual"

    with SessionLocal() as db:
        entry = db.scalar(
            select(AuditLog).where(AuditLog.action == "sensitivity.downgrade")
        )
    assert entry is not None
    assert entry.detail["resource_type"] == "knowledge_document"
    assert entry.detail["from"] == "L3" and entry.detail["to"] == "L2"


def test_document_metadata_update_keeps_other_fields(client):
    base = _create_base(client, "L1")
    document = _add_document(client, base["id"])
    response = client.patch(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/metadata",
        json={"category": "运维"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["category"] == "运维"
    assert response.json()["sensitivity"] == "L1"