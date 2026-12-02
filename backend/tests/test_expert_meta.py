"""专家机制：元数据加载、捆绑资源落地、默认 Agent。

覆盖从 Octop `infra/agents/experts/` 搬来的这层机制：
- 模板库里的 `experts.json` 解析；
- 创建 Agent 时欢迎语 / 快捷提示落到 Agent 行；
- 捆绑技能自动绑定、捆绑子代理连带创建；
- 没有 Agent 的租户按需建默认 Agent。
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import Agent, Skill
from app.services import agent_templates, default_agent, expert_meta

# ---------------------------------------------------------------------------
# 元数据解析
# ---------------------------------------------------------------------------


def test_expert_catalog_loads_bundled_metadata():
    catalog = agent_templates.load_catalog()
    assert catalog.experts, "模板库应带专家元数据"
    orchestrator = catalog.experts.get("agents-orchestrator")
    assert orchestrator is not None
    assert orchestrator.quick_prompts
    assert orchestrator.subagents


def test_expert_metadata_is_shared_across_locales():
    """元数据语言无关：同一 slug 的中英模板共用一份。"""
    catalog = agent_templates.load_catalog()
    zh = catalog.get("agents-orchestrator", locale="zh")
    en = catalog.get("agents-orchestrator", locale="en")
    assert zh is not None and en is not None
    assert zh.expert is not None and en.expert is not None
    assert zh.expert == en.expert


def test_template_without_expert_metadata_has_none():
    catalog = agent_templates.load_catalog()
    plain = catalog.get("academic-anthropologist", locale="zh")
    assert plain is not None
    # 没配元数据的模板是 None，而不是一个全空的壳。
    assert plain.expert is None


def test_missing_experts_file_is_not_an_error(tmp_path):
    """没有 experts.json 是正常情况，不是错误。"""
    catalog = expert_meta.load_expert_catalog(tmp_path)
    assert catalog.experts == {}


def test_broken_experts_file_is_skipped(tmp_path):
    (tmp_path / "experts.json").write_text("{ 不是合法 JSON", encoding="utf-8")
    catalog = expert_meta.load_expert_catalog(tmp_path)
    assert catalog.experts == {}


def test_quick_prompt_requires_both_title_and_prompt():
    meta = expert_meta.parse_expert_meta(
        "x",
        {"quick_prompts": [{"title": "只有标题"}, {"prompt": "只有正文"}, {"title": "好", "prompt": "行"}]},
    )
    assert meta is not None
    # 缺一半的条目直接丢掉——只有标题是按钮没内容，只有正文没法展示。
    assert len(meta.quick_prompts) == 1
    assert meta.quick_prompts[0].title == "好"


def test_empty_expert_entry_is_dropped():
    assert expert_meta.parse_expert_meta("x", {}) is None
    assert expert_meta.parse_expert_meta("x", {"skills": []}) is None


def test_quick_prompts_are_capped():
    raw = {"quick_prompts": [{"title": f"t{i}", "prompt": f"p{i}"} for i in range(50)]}
    meta = expert_meta.parse_expert_meta("x", raw)
    assert meta is not None
    assert len(meta.quick_prompts) == expert_meta.MAX_QUICK_PROMPTS


def test_subagent_requires_name_and_prompt():
    meta = expert_meta.parse_expert_meta(
        "x",
        {"subagents": [{"name": "有名字没提示词"}, {"system_prompt": "有提示词没名字"}, {"name": "好", "system_prompt": "也齐"}]},
    )
    assert meta is not None
    assert len(meta.subagents) == 1
    assert meta.subagents[0].name == "好"


# ---------------------------------------------------------------------------
# 创建 Agent 时落地
# ---------------------------------------------------------------------------


def test_instantiate_lands_welcome_message_and_quick_prompts(client):
    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    agent = response.json()["agent"]
    assert agent["welcome_message"]
    assert agent["quick_prompts"]
    first = agent["quick_prompts"][0]
    assert first["title"] and first["prompt"]


def test_agent_without_expert_has_empty_metadata(client):
    response = client.post(
        "/api/v1/agent-templates/academic-anthropologist/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    agent = response.json()["agent"]
    assert agent["welcome_message"] is None
    assert agent["quick_prompts"] == []


def test_instantiate_creates_bundled_subagents(client):
    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    parent_id = response.json()["agent"]["id"]

    with SessionLocal() as db:
        children = db.scalars(
            select(Agent).where(Agent.name.like("智能体指挥家-%"))
        ).all()
    assert len(children) == 2, "捆绑子代理应各创建一行 Agent"
    for child in children:
        assert child.id != parent_id
        assert child.system_prompt
        # 子代理是普通 Agent：模型一样、能被派活。
        assert child.model


def test_bundled_subagent_names_do_not_collide(client):
    """同名模板建两次，第二个的子代理名字要自动避开撞名。"""
    for _ in range(2):
        response = client.post(
            "/api/v1/agent-templates/agents-orchestrator/instantiate",
            json={"locale": "zh"},
        )
        assert response.status_code == 201, response.text
    with SessionLocal() as db:
        names = [row.name for row in db.scalars(select(Agent)).all()]
    assert len(names) == len(set(names)), "Agent 名字不该重复"


def test_bundled_skill_is_bound_when_it_exists(client):
    with SessionLocal() as db:
        db.add(Skill(name="demo-skill", description="演示", instructions="做点事"))
        db.commit()

    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    assert "demo-skill" in response.json()["agent"]["skill_names"]


def test_missing_bundled_skill_does_not_block_creation(client):
    """捆绑技能不存在时跳过绑定，但创建必须成功。"""
    catalog = agent_templates.load_catalog()
    orchestrator = catalog.experts["agents-orchestrator"]
    assert orchestrator.skills == (), "本仓的 orchestrator 暂未捆绑技能"

    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text


# ---------------------------------------------------------------------------
# 默认 Agent
# ---------------------------------------------------------------------------


def test_default_agent_created_when_tenant_has_none(client):
    response = client.get("/api/v1/agents")
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1, "空租户应自动建一个默认 Agent"
    assert items[0]["name"] == default_agent.DEFAULT_AGENT_NAME
    assert items[0]["system_prompt"]


def test_default_agent_not_created_twice(client):
    client.get("/api/v1/agents")
    client.get("/api/v1/agents")
    with SessionLocal() as db:
        agents = db.scalars(select(Agent)).all()
    assert len(agents) == 1


def test_default_agent_not_created_when_tenant_has_agents(client):
    with SessionLocal() as db:
        db.add(Agent(name="手建的", system_prompt="x", model="m"))
        db.commit()
    client.get("/api/v1/agents")
    with SessionLocal() as db:
        names = {row.name for row in db.scalars(select(Agent)).all()}
    assert names == {"手建的"}, "已有 Agent 时不该塞一个默认的进来"


def test_default_agent_creation_failure_does_not_block_listing(client, monkeypatch):
    """默认 Agent 建不出来也不能挡住用户进工作区。"""
    monkeypatch.setattr(
        default_agent,
        "instantiate_agent",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    response = client.get("/api/v1/agents")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


# ---------------------------------------------------------------------------
# 接口暴露
# ---------------------------------------------------------------------------


def test_template_list_exposes_expert_metadata(client):
    response = client.get("/api/v1/agent-templates", params={"locale": "zh"})
    assert response.status_code == 200, response.text
    items = {item["slug"]: item for item in response.json()["templates"]}
    orchestrator = items["agents-orchestrator"]
    assert orchestrator["welcome_message"]
    assert len(orchestrator["quick_prompts"]) > 0
    assert len(orchestrator["bundled_subagents"]) == 2
    # 没配元数据的模板带空值，不报错。
    plain = items["academic-anthropologist"]
    assert plain["welcome_message"] == ""
    assert plain["quick_prompts"] == []
    assert plain["bundled_subagents"] == []


def test_template_detail_exposes_expert_metadata(client):
    response = client.get("/api/v1/agent-templates/agents-orchestrator")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["welcome_message"]
    assert body["quick_prompts"]
    assert body["bundled_subagents"]


# ---------------------------------------------------------------------------
# 库内文件自检
# ---------------------------------------------------------------------------


def test_experts_file_slugs_all_exist():
    """experts.json 里引用的 slug 必须真的对应一个模板——否则元数据是死的。"""
    root = agent_templates.LIBRARY_ROOT
    raw = json.loads((root / "experts.json").read_text(encoding="utf-8"))
    catalog = agent_templates.load_catalog()
    for slug in raw.get("experts", {}):
        assert slug in catalog.templates, f"experts.json 引用了不存在的模板：{slug}"
