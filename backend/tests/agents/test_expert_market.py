"""专家市场：发布、列表、安装、卸载、签名与租户隔离。"""

from __future__ import annotations

import hashlib
import hmac
import json

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, Skill

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731
KEY = "test-secrets-key"


def _manifest(name: str = "ops-pack", version: str = "1.0.0") -> dict:
    return {
        "name": name,
        "version": version,
        "description": "运维专家包",
        "author": "tester",
        "skills": [
            {"name": "sop", "description": "巡检规范", "instructions": "按步骤巡检"},
        ],
        "agents": [
            {
                "name": "巡检助手",
                "description": "帮你巡检",
                "system_prompt": "你是巡检助手",
                "skills": ["sop"],
                "welcome_message": "你好，需要巡检哪里？",
            },
        ],
    }


def _raw(manifest: dict) -> bytes:
    return json.dumps(manifest, ensure_ascii=False).encode("utf-8")


def _publish(client, manifest: dict, *, headers: dict | None = None, signature: str | None = None):
    data = {"signature": signature} if signature else None
    return client.post(
        "/api/v1/expert-packages/publish",
        files={"file": ("pack.json", _raw(manifest), "application/json")},
        data=data,
        headers=headers,
    )


def test_publish_and_list(client):
    response = _publish(client, _manifest())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "ops-pack"
    assert body["version"] == "1.0.0"
    assert len(body["sha256"]) == 64
    assert body["signed"] is False

    packages = client.get("/api/v1/expert-packages").json()
    assert len(packages) == 1
    assert packages[0]["latest_version"] == "1.0.0"
    assert packages[0]["installed_version"] is None

    detail = client.get("/api/v1/expert-packages/ops-pack").json()
    assert detail["package"]["name"] == "ops-pack"
    assert [item["version"] for item in detail["versions"]] == ["1.0.0"]


def test_publish_is_idempotent_for_identical_content(client):
    first = _publish(client, _manifest()).json()
    second = _publish(client, _manifest())
    assert second.status_code == 201
    assert second.json()["sha256"] == first["sha256"]


def test_same_version_with_different_content_is_rejected(client):
    _publish(client, _manifest())
    changed = _manifest()
    changed["description"] = "改过的说明"
    response = _publish(client, changed)
    assert response.status_code == 409


def test_install_creates_agents_and_skills(client):
    _publish(client, _manifest())
    response = client.post("/api/v1/expert-packages/ops-pack/install", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["agents"] == 1
    assert body["skills"] == 1

    with SessionLocal() as db:
        assert db.query(Agent).filter_by(name="巡检助手").one().system_prompt == "你是巡检助手"
        assert db.query(Skill).filter_by(name="sop").one().instructions == "按步骤巡检"

    installed = client.get("/api/v1/expert-packages").json()[0]
    assert installed["installed_version"] == "1.0.0"


def test_upgrade_keeps_managed_ids_and_adds_resources(client):
    assert _publish(client, _manifest()).status_code == 201
    path = "/api/v1/expert-packages/ops-pack"
    installed = client.post(f"{path}/install", json={}).json()
    with SessionLocal() as db:
        agent_id = db.query(Agent).filter_by(name="巡检助手").one().id
        skill_id = db.query(Skill).filter_by(name="sop").one().id

    next_version = _manifest(version="1.1.0")
    next_version["agents"][0]["system_prompt"] = "新版提示词"
    next_version["skills"][0]["instructions"] = "新版技能"
    next_version["skills"].append({"name": "repair", "instructions": "修复"})
    assert _publish(client, next_version).status_code == 201
    response = client.post(f"{path}/upgrade", json={"version": "1.1.0"})
    assert response.status_code == 200, response.text
    assert response.json()["installation_id"] == installed["installation_id"]
    assert response.json()["skills"] == 2
    with SessionLocal() as db:
        agent = db.get(Agent, agent_id)
        skill = db.get(Skill, skill_id)
        assert agent is not None and agent.system_prompt == "新版提示词"
        assert skill is not None and skill.instructions == "新版技能"
    assert client.post(f"{path}/upgrade", json={"version": "1.0.0"}).status_code == 409


def test_upgrade_rolls_back_if_agent_has_local_edits(client):
    assert _publish(client, _manifest()).status_code == 201
    path = "/api/v1/expert-packages/ops-pack"
    assert client.post(f"{path}/install", json={}).status_code == 200
    with SessionLocal() as db:
        db.query(Agent).filter_by(name="巡检助手").one().description = "本地修改"
        db.commit()
    next_version = _manifest(version="1.1.0")
    next_version["skills"][0]["instructions"] = "新版技能"
    assert _publish(client, next_version).status_code == 201
    assert client.post(f"{path}/upgrade", json={}).status_code == 409
    assert client.get(path).json()["package"]["installed_version"] == "1.0.0"
    with SessionLocal() as db:
        assert db.query(Agent).filter_by(name="巡检助手").one().description == "本地修改"
        assert db.query(Skill).filter_by(name="sop").one().instructions == "按步骤巡检"


def test_install_twice_is_rejected(client):
    _publish(client, _manifest())
    assert client.post("/api/v1/expert-packages/ops-pack/install", json={}).status_code == 200
    again = client.post("/api/v1/expert-packages/ops-pack/install", json={})
    assert again.status_code == 409


def test_install_is_blocked_by_an_existing_skill_with_the_same_name(client):
    client.post("/api/v1/skills", json={"name": "sop", "description": "", "instructions": "本地版本"})
    _publish(client, _manifest())
    response = client.post("/api/v1/expert-packages/ops-pack/install", json={})
    assert response.status_code == 409
    assert "sop" in response.json()["error"]["message"]


def test_uninstall_deletes_unmodified_resources(client):
    _publish(client, _manifest())
    client.post("/api/v1/expert-packages/ops-pack/install", json={})
    response = client.post("/api/v1/expert-packages/ops-pack/uninstall")
    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(body["deleted"]) == ["agent:巡检助手", "skill:sop"]
    assert body["skipped"] == []
    with SessionLocal() as db:
        assert db.query(Agent).filter_by(name="巡检助手").count() == 0
        assert db.query(Skill).filter_by(name="sop").count() == 0


def test_uninstall_skips_resources_the_user_modified(client):
    _publish(client, _manifest())
    client.post("/api/v1/expert-packages/ops-pack/install", json={})
    with SessionLocal() as db:
        agent = db.query(Agent).filter_by(name="巡检助手").one()
        agent.system_prompt = "用户改过的提示词"
        db.commit()

    body = client.post("/api/v1/expert-packages/ops-pack/uninstall").json()
    assert body["skipped"] == ["agent:巡检助手"]
    with SessionLocal() as db:
        assert db.query(Agent).filter_by(name="巡检助手").count() == 1


def test_signed_package_is_verified(client, monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", KEY)
    raw = _raw(_manifest())
    signature = hmac.new(KEY.encode(), raw, hashlib.sha256).hexdigest()

    response = client.post(
        "/api/v1/expert-packages/publish",
        files={"file": ("pack.json", raw, "application/json")},
        data={"signature": signature},
    )
    assert response.status_code == 201, response.text
    assert response.json()["signed"] is True

    bad = client.post(
        "/api/v1/expert-packages/publish",
        files={"file": ("other.json", _raw(_manifest(name="bad-pack")), "application/json")},
        data={"signature": "0" * 64},
    )
    assert bad.status_code == 422


def test_invalid_manifests_are_rejected(client):
    cases = [
        {"name": "Bad Name", "version": "1.0.0", "agents": [{"name": "a"}]},
        {"name": "ok", "version": "not-a-version", "agents": [{"name": "a"}]},
        {"name": "ok", "version": "1.0.0"},
        {"name": "ok", "version": "1.0.0", "knowledge": [{"name": "kb"}]},
    ]
    for manifest in cases:
        response = _publish(client, manifest)
        assert response.status_code == 422, manifest


def test_developer_cannot_publish(client, make_key):
    developer = make_key("developer")
    response = _publish(client, _manifest(), headers=H(developer))
    assert response.status_code == 403


def test_packages_are_tenant_scoped(client, tenant_key):
    _publish(client, _manifest())
    other = tenant_key("tenant-b")
    assert client.get("/api/v1/expert-packages", headers=H(other)).json() == []
    assert client.get("/api/v1/expert-packages/ops-pack", headers=H(other)).status_code == 404


def test_market_actions_are_audited(client):
    _publish(client, _manifest())
    client.post("/api/v1/expert-packages/ops-pack/install", json={})
    client.post("/api/v1/expert-packages/ops-pack/uninstall")

    logs = client.get("/api/v1/audit-logs", params={"action": "expert."}).json()
    actions = {item["action"] for item in logs["items"]}
    assert {"expert.publish", "expert.install", "expert.uninstall"} <= actions
