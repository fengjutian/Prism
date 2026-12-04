"""备份与恢复：导出结构、导入语义、边界。"""

import json

from app.core.config import settings


def _export(client) -> dict:
    response = client.get("/api/v1/backup/export")
    assert response.status_code == 200, response.text
    return json.loads(response.text)


def _import(client, payload: dict):
    return client.post(
        "/api/v1/backup/import",
        content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )


def _seed(client, agent) -> dict:
    """造一点各类数据：技能、工具、会话+消息、记忆、知识库、cron。"""
    skill = client.post(
        "/api/v1/skills",
        json={"name": "polite", "description": "礼貌", "instructions": "总是礼貌"},
    ).json()
    client.patch(f"/api/v1/agents/{agent['id']}", json={"skill_names": ["polite"]})

    client.post(
        "/api/v1/tools",
        json={
            "name": "echo",
            "description": "回显",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "echo", "effect": "allow"},
    )
    conversation = client.post(
        f"/api/v1/agents/{agent['id']}/conversations", json={"title": "备份会话"}
    ).json()
    client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "你好"})
    client.post("/api/v1/memories", json={"content": "用户偏好深色主题", "agent_id": agent["id"]})

    base = client.post("/api/v1/knowledge-bases", json={"name": "手册"}).json()
    client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "预算.txt", "content": "预算管理的第一条原则是先冻结非必要支出。"},
    )
    client.post(
        f"/api/v1/agents/{agent['id']}/cron",
        json={"name": "每日", "prompt": "总结一下", "schedule": "0 9 * * *"},
    )
    return {"skill": skill, "conversation": conversation, "base": base}


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


def test_export_contains_all_sections(client, agent):
    _seed(client, agent)
    payload = _export(client)

    assert payload["format"] == "agent-platform-backup"
    assert payload["version"] == 1
    assert payload["tenant_id"] == "default"
    for section in (
        "agents",
        "skills",
        "tools",
        "policy_rules",
        "conversations",
        "messages",
        "memories",
        "knowledge_bases",
        "knowledge_documents",
        "cron_jobs",
    ):
        assert section in payload["data"]
        assert payload["counts"][section] == len(payload["data"][section])


def test_export_never_contains_api_keys(client, agent):
    payload = _export(client)
    blob = json.dumps(payload)
    assert "key_hash" not in blob
    assert "api_keys" not in payload["data"]
    # 明文 key 更不可能出现
    assert "oak_" not in blob


def test_export_has_attachment_header(client):
    response = client.get("/api/v1/backup/export")
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["content-type"].startswith("application/json")


def test_export_is_audited(client):
    _export(client)
    logs = client.get("/api/v1/audit-logs", params={"action": "backup.export"}).json()
    assert logs["total"] == 1


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------


def test_round_trip_restores_data(client, agent):
    _seed(client, agent)
    payload = _export(client)

    # 清空一个技能后重新导入：同名跳过，其余新建
    # 先摘掉 Agent 上的引用：技能被引用时不允许删除（409）。
    # 原来这里直接 DELETE 却不看状态码，而那时根本没有 DELETE 端点，
    # 一直静默走 405——测试看着是「清空后再导入」，其实什么都没清掉。
    client.patch(f"/api/v1/agents/{agent['id']}", json={"skill_names": []})
    skill_id = payload["data"]["skills"][0]["id"]
    assert client.delete(f"/api/v1/skills/{skill_id}").status_code == 204

    response = _import(client, payload)
    assert response.status_code == 200, response.text
    result = response.json()

    assert result["created"]["agents"] >= 1
    assert result["created"]["messages"] >= 2
    assert result["created"]["knowledge_documents"] == 1
    assert result["created"]["cron_jobs"] == 1

    # 导入后的 Agent 数翻倍，且新 Agent 有一份独立会话
    agents = client.get("/api/v1/agents").json()
    assert agents["total"] == 2

    new_agent = next(item for item in agents["items"] if item["id"] != agent["id"])
    conversations = client.get(f"/api/v1/agents/{new_agent['id']}/conversations").json()
    assert conversations["total"] == 1

    conversation_id = conversations["items"][0]["id"]
    messages = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()
    assert messages["total"] == 2

    # 策略规则跟着新 Agent 走
    rules = client.get("/api/v1/policy-rules").json()
    assert any(rule["agent_id"] == new_agent["id"] for rule in rules["items"])


def test_import_skips_duplicate_names(client, agent):
    _seed(client, agent)
    payload = _export(client)

    # 原样再导一次：技能与工具同名，必须跳过而不是报 409
    response = _import(client, payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["skipped"]["skills"] == 1
    assert result["skipped"]["tools"] == 1
    assert result["created"]["agents"] == 1


def test_import_skips_agents_with_oversized_prompts(client, agent, monkeypatch):
    """超限的 Agent 不导进来——导进来也是「改不动」的坏数据。

    编辑接口按同一个上限校验，超限的 Agent 连改名都改不了。
    """
    monkeypatch.setattr(settings, "agent_system_prompt_max_chars", 100)
    payload = _export(client)
    agents = payload["data"]["agents"]
    assert agents
    for item in agents:
        item["system_prompt"] = "x" * 200

    response = _import(client, payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["skipped"]["agents"] == len(agents)
    assert body["created"].get("agents", 0) == 0


def test_import_recomputes_cron_schedule(client, agent):
    _seed(client, agent)
    payload = _export(client)
    response = _import(client, payload)
    assert response.status_code == 200

    jobs = client.get(f"/api/v1/agents/{agent['id']}/cron").json()
    assert jobs["total"] == 1

    # 新 Agent 的任务排期应该在未来（按导入时间重算）
    new_agent = next(
        item for item in client.get("/api/v1/agents").json()["items"] if item["id"] != agent["id"]
    )
    new_jobs = client.get(f"/api/v1/agents/{new_agent['id']}/cron").json()
    assert new_jobs["total"] == 1
    assert new_jobs["items"][0]["next_run_at"] > jobs["items"][0]["created_at"]


def test_import_rejects_unknown_format(client):
    response = _import(client, {"format": "something-else", "version": 1, "data": {}})
    assert response.status_code == 422
    assert "不是本平台的备份文件" in response.json()["error"]["message"]


def test_import_rejects_unknown_version(client):
    response = _import(client, {"format": "agent-platform-backup", "version": 99, "data": {}})
    assert response.status_code == 422
    assert "版本不支持" in response.json()["error"]["message"]


def test_import_rejects_bad_json(client):
    response = client.post(
        "/api/v1/backup/import",
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


def test_import_rejects_empty_body(client):
    response = client.post(
        "/api/v1/backup/import", content=b"", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422


def test_import_rejects_oversized_payload(client, monkeypatch):
    monkeypatch.setattr(settings, "backup_max_bytes", 10)
    response = client.post(
        "/api/v1/backup/import",
        content=b'{"format":"agent-platform-backup","version":1,"data":{}}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_import_requires_permission(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/backup/import",
        content=b'{"format":"agent-platform-backup","version":1,"data":{}}',
        headers={
            "Authorization": f"Bearer {viewer}",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 403


def test_export_requires_permission(client, make_key):
    viewer = make_key("viewer")
    assert (
        client.get("/api/v1/backup/export", headers={"Authorization": f"Bearer {viewer}"}).status_code
        == 403
    )


def test_import_is_tenant_scoped(client, agent, tenant_key):
    _seed(client, agent)
    payload = _export(client)

    other = tenant_key("tenant-b")
    response = client.post(
        "/api/v1/backup/import",
        content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {other}", "Content-Type": "application/json"},
    )
    assert response.status_code == 200

    # 导入落在 B 租户：B 自己有数据，默认租户数量不变
    assert client.get("/api/v1/agents").json()["total"] == 1
    b_agents = client.get(
        "/api/v1/agents", headers={"Authorization": f"Bearer {other}"}
    ).json()
    assert b_agents["total"] == 1


def test_import_tolerates_orphan_messages(client):
    payload = {
        "format": "agent-platform-backup",
        "version": 1,
        "data": {
            "messages": [{"conversation_id": "missing", "role": "user", "content": "x"}],
            "policy_rules": [{"agent_id": "missing", "tool_name": "echo", "effect": "allow"}],
            "cron_jobs": [{"agent_id": "missing", "name": "x", "prompt": "x", "schedule": "0 9 * * *"}],
        },
    }
    response = _import(client, payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == {}
    assert body["skipped"]["messages"] == 1
    assert body["skipped"]["policy_rules"] == 1
    assert body["skipped"]["cron_jobs"] == 1
