"""Agent 配置版本：自动存版、回滚、边界。

要守住的性质：

1. **每次真的改动都留一版**——改了什么要说得清（`changed`）；
   没真改就不留版本（一次误触的重复保存不该在历史里留噪声）。
2. **回滚只动快照里有的字段**——工具授权一概不动。
3. **回滚不产生新版本**——回滚是回到一个已有的点，不是产生一个新的点。
4. **回滚必须诚实**——技能没了就 422，不能回滚成一个残缺状态
   （运行时对缺失的技能是"跳过而不报错"，那会看起来成功、实际少一组指令）。
5. **版本表有上限**——超了删最旧的同源版本；手动版本不被自动清理。
"""

from __future__ import annotations

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import Agent, Skill
from app.services.agents import agent_versions


def _versions(client, agent_id: str) -> list[dict]:
    response = client.get(f"/api/v1/agents/{agent_id}/versions")
    assert response.status_code == 200, response.text
    return response.json()


def _create_agent(client, **overrides) -> dict:
    payload = {
        "name": "版本测试 Agent",
        "description": "初始描述",
        "system_prompt": "初始 prompt",
        "model": "gpt-4o-mini",
    }
    payload.update(overrides)
    response = client.post("/api/v1/agents", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 自动存版
# ---------------------------------------------------------------------------


def test_creating_an_agent_stores_version_1(client):
    agent = _create_agent(client)

    versions = _versions(client, agent["id"])
    assert len(versions) == 1
    assert versions[0]["version"] == 1
    assert versions[0]["source"] == "auto"
    # 第一版是初始状态：所有字段都算"改过"
    assert "system_prompt" in versions[0]["changed"]


def test_updating_an_agent_stores_a_new_version(client):
    agent = _create_agent(client)

    client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"system_prompt": "改过的 prompt"},
    )

    versions = _versions(client, agent["id"])
    assert len(versions) == 2
    assert versions[0]["version"] == 2  # 降序，最新在前
    assert versions[1]["version"] == 1


def test_changed_lists_only_what_changed(client):
    agent = _create_agent(client)

    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})

    latest = _versions(client, agent["id"])[0]
    assert latest["changed"] == ["model"]


def test_a_save_that_changes_nothing_creates_no_version(client):
    """重复保存同样的内容不该在历史里留噪声版本。"""
    agent = _create_agent(client)

    response = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"system_prompt": "初始 prompt"},
    )
    assert response.status_code == 200

    assert len(_versions(client, agent["id"])) == 1


def test_version_list_does_not_include_the_snapshot(client):
    """50 个版本 × 两万字 prompt 是个不小的响应，列表里用不上正文。"""
    agent = _create_agent(client)

    item = _versions(client, agent["id"])[0]
    assert "snapshot" not in item
    assert "system_prompt" not in item


def test_version_list_body_does_not_leak_the_prompt(client):
    """直接看响应体：正文一个字都不该漏出去。"""
    agent = _create_agent(client, system_prompt="一段很特殊的提示词 SECRET_MARKER")

    raw = client.get(f"/api/v1/agents/{agent['id']}/versions").text
    assert "SECRET_MARKER" not in raw


def test_version_detail_includes_the_snapshot(client):
    agent = _create_agent(client)

    listed = _versions(client, agent["id"])[0]
    detail = client.get(
        f"/api/v1/agents/{agent['id']}/versions/{listed['id']}"
    ).json()
    assert detail["snapshot"]["system_prompt"] == "初始 prompt"
    assert detail["snapshot"]["name"] == "版本测试 Agent"


def test_manual_snapshot_keeps_its_label(client):
    agent = _create_agent(client)

    response = client.post(
        f"/api/v1/agents/{agent['id']}/versions", json={"label": "上线前"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["label"] == "上线前"
    assert body["source"] == "manual"
    assert body["version"] == 2


# ---------------------------------------------------------------------------
# 回滚
# ---------------------------------------------------------------------------


def test_restore_brings_the_agent_back(client):
    agent = _create_agent(client)
    original = agent["system_prompt"]

    client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"system_prompt": "改坏了", "model": "gpt-4o"},
    )
    first = _versions(client, agent["id"])[-1]

    response = client.post(
        f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["agent"]["system_prompt"] == original
    assert body["agent"]["model"] == "gpt-4o-mini"
    assert body["restored_version"] == 1


def test_restore_reports_which_fields_changed(client):
    agent = _create_agent(client)
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    first = _versions(client, agent["id"])[-1]

    body = client.post(
        f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore"
    ).json()
    assert body["changed_fields"] == ["model"]


def test_restore_does_not_create_a_new_version(client):
    """回滚是回到一个已有的点，不是产生一个新的点。"""
    agent = _create_agent(client)
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    before = len(_versions(client, agent["id"]))
    first = _versions(client, agent["id"])[-1]

    client.post(f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore")

    assert len(_versions(client, agent["id"])) == before


def test_the_current_version_is_marked(client):
    """回滚之后最后一版不再等于当前状态——没有标记用户只能靠猜。"""
    agent = _create_agent(client)
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})

    versions = _versions(client, agent["id"])
    assert [item["is_current"] for item in versions] == [True, False]

    first = versions[-1]
    client.post(f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore")

    versions = _versions(client, agent["id"])
    # 最后一版（v2）不再是当前状态；v1 是
    assert [item["is_current"] for item in versions] == [False, True]
    assert versions[-1]["version"] == 1


def test_no_version_matches_after_an_external_edit(client):
    """通过别的途径改了 Agent，当前状态可能对不上任何一版——这时不能瞎标。"""
    agent = _create_agent(client)
    with SessionLocal() as db:
        item = db.get(Agent, agent["id"])
        item.system_prompt = "绕过接口改的"
        db.commit()

    versions = _versions(client, agent["id"])
    assert not any(item["is_current"] for item in versions)


def test_restore_writes_an_audit_entry(client):
    agent = _create_agent(client)
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    first = _versions(client, agent["id"])[-1]

    client.post(f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore")

    audits = client.get("/api/v1/audit-logs?limit=50").json()["items"]
    assert any(entry["action"] == "agent.version.restored" for entry in audits)


def test_restore_does_not_touch_tool_authorization(client, agent):
    """快照里没有工具授权，回滚就不该去动它。"""
    rule = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "echo",
            "effect": "allow",
            "priority": 10,
        },
    )
    assert rule.status_code == 201, rule.text

    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    first = _versions(client, agent["id"])[-1]
    client.post(f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore")

    rules = client.get("/api/v1/policy-rules").json()["items"]
    assert any(item["tool_name"] == "echo" for item in rules)


def test_restore_fails_when_a_skill_is_gone(client):
    """回滚成残缺状态比不回滚更糟——运行时对缺失技能是"跳过而不报错"。"""
    client.post(
        "/api/v1/skills",
        json={"name": "temp_skill", "instructions": "做点什么"},
    )
    agent = _create_agent(client, skill_names=["temp_skill"])
    first = _versions(client, agent["id"])[-1]

    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    # 技能没有删除端点，直接从库里删掉来模拟"技能没了"
    with SessionLocal() as db:
        skill = db.scalar(select(Skill).where(Skill.name == "temp_skill"))
        assert skill is not None
        db.delete(skill)
        db.commit()

    response = client.post(
        f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore"
    )
    assert response.status_code == 422
    # Agent 没有被改坏
    assert client.get(f"/api/v1/agents/{agent['id']}").json()["model"] == "gpt-4o"


def test_restore_succeeds_when_the_skill_is_only_disabled(client):
    """停用是管理员的选择，不是"技能没了"——回滚不该因此失败。"""
    client.post(
        "/api/v1/skills",
        json={"name": "temp_skill", "instructions": "做点什么"},
    )
    agent = _create_agent(client, skill_names=["temp_skill"])
    first = _versions(client, agent["id"])[-1]

    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    listed = client.get("/api/v1/skills").json()["items"]
    skill_id = next(item["id"] for item in listed if item["name"] == "temp_skill")
    assert client.patch(f"/api/v1/skills/{skill_id}", json={"enabled": False}).status_code == 200

    response = client.post(
        f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore"
    )
    assert response.status_code == 200, response.text
    assert response.json()["agent"]["skill_names"] == ["temp_skill"]
    # 回滚成功，但必须明说这一项不会生效
    assert response.json()["inactive_skills"] == ["temp_skill"]


def test_restore_reports_no_inactive_skills_when_all_are_enabled(client):
    """全都启用时是空列表——不要为了「有话可说」编一条提示。"""
    client.post(
        "/api/v1/skills",
        json={"name": "active_skill", "instructions": "做点什么"},
    )
    agent = _create_agent(client, skill_names=["active_skill"])
    first = _versions(client, agent["id"])[-1]

    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "gpt-4o"})
    response = client.post(
        f"/api/v1/agents/{agent['id']}/versions/{first['id']}/restore"
    )
    assert response.status_code == 200, response.text
    assert response.json()["inactive_skills"] == []


def test_restore_to_an_unknown_version_is_404(client):
    agent = _create_agent(client)
    response = client.post(
        f"/api/v1/agents/{agent['id']}/versions/00000000-0000-0000-0000-000000000000/restore"
    )
    assert response.status_code == 404


def test_version_of_another_agent_is_404(client):
    """按 id 取版本时必须带 agent_id 条件，否则能读到别的 Agent 的版本。"""
    first = _create_agent(client, name="甲")
    second = _create_agent(client, name="乙")
    listed = _versions(client, first["id"])[0]

    response = client.get(f"/api/v1/agents/{second['id']}/versions/{listed['id']}")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 上限
# ---------------------------------------------------------------------------


def test_old_auto_versions_are_pruned(client):
    agent = _create_agent(client)
    with SessionLocal() as db:
        item = db.get(Agent, agent["id"])
        for index in range(agent_versions.MAX_AUTO_VERSIONS + 10):
            item.system_prompt = f"prompt {index}"
            db.flush()
            agent_versions.create_version(db, item, source=agent_versions.SOURCE_AUTO)
        db.commit()

    versions = _versions(client, agent["id"])
    auto = [item for item in versions if item["source"] == "auto"]
    assert len(auto) == agent_versions.MAX_AUTO_VERSIONS
    # 删的是最旧的，最新的（当前状态）必须还在
    assert max(item["version"] for item in auto) == versions[0]["version"]


def test_manual_versions_survive_auto_pruning(client):
    agent = _create_agent(client)
    client.post(f"/api/v1/agents/{agent['id']}/versions", json={"label": "里程碑"})
    with SessionLocal() as db:
        item = db.get(Agent, agent["id"])
        for index in range(agent_versions.MAX_AUTO_VERSIONS + 10):
            item.system_prompt = f"prompt {index}"
            db.flush()
            agent_versions.create_version(db, item, source=agent_versions.SOURCE_AUTO)
        db.commit()

    versions = _versions(client, agent["id"])
    manual = [item for item in versions if item["source"] == "manual"]
    assert len(manual) == 1
    assert manual[0]["label"] == "里程碑"


# ---------------------------------------------------------------------------
# 隔离与权限
# ---------------------------------------------------------------------------


def test_versions_are_tenant_scoped(client, tenant_key):
    agent = _create_agent(client)

    other = tenant_key("tenant-versions-a")
    headers = {"Authorization": f"Bearer {other}"}
    assert client.get(f"/api/v1/agents/{agent['id']}/versions", headers=headers).status_code == 404


def test_viewer_cannot_write_versions(client, make_key):
    agent = _create_agent(client)
    viewer = make_key("viewer")
    headers = {"Authorization": f"Bearer {viewer}"}

    assert client.get(f"/api/v1/agents/{agent['id']}/versions", headers=headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/agents/{agent['id']}/versions", json={}, headers=headers
        ).status_code
        == 403
    )


def test_deleting_an_agent_deletes_its_versions(client):
    agent = _create_agent(client)
    assert client.delete(f"/api/v1/agents/{agent['id']}").status_code == 204

    with SessionLocal() as db:
        assert agent_versions.list_versions(db, agent["id"]) == []


# ---------------------------------------------------------------------------
# 呈现层：欢迎语与快捷提示
# ---------------------------------------------------------------------------


def test_presentation_fields_persist_without_creating_a_version(client):
    """呈现层改动要存下来，但不进快照——回滚配置不该把用户后来改的欢迎语带走。"""
    agent = _create_agent(client)

    response = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={
            "welcome_message": "把需求丢给我",
            "quick_prompts": [
                {"title": "拆解需求", "prompt": "拆一下 {{需求}}", "icon": "list-checks"},
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["welcome_message"] == "把需求丢给我"
    # 写库时 exclude_unset 仍然不落默认值；但读取模型是 QuickPromptRead，
    # 会把 icon/color 补齐成完整形状（前端按可选字段渲染，多出的默认值无影响）。
    assert body["quick_prompts"] == [
        {"title": "拆解需求", "prompt": "拆一下 {{需求}}", "icon": "list-checks", "color": ""}
    ]
    # 只有创建时那一版；呈现层变化不产生噪声版本。
    assert len(_versions(client, agent["id"])) == 1


def test_presentation_fields_can_be_cleared(client):
    agent = _create_agent(client)
    client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"welcome_message": "hi", "quick_prompts": [{"title": "a", "prompt": "b"}]},
    )

    response = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"welcome_message": None, "quick_prompts": []},
    )
    assert response.status_code == 200, response.text
    assert response.json()["welcome_message"] is None
    assert response.json()["quick_prompts"] == []


def test_quick_prompts_reject_partial_and_oversized_rows(client):
    agent = _create_agent(client)
    url = f"/api/v1/agents/{agent['id']}"

    missing_prompt = client.patch(url, json={"quick_prompts": [{"title": "只有标题"}]})
    assert missing_prompt.status_code == 422, missing_prompt.text

    too_many = client.patch(
        url,
        json={"quick_prompts": [{"title": f"t{i}", "prompt": "p"} for i in range(13)]},
    )
    assert too_many.status_code == 422, too_many.text

    explicit_null = client.patch(url, json={"quick_prompts": None})
    assert explicit_null.status_code == 422, explicit_null.text
