"""专家机制：元数据加载、捆绑资源落地、默认 Agent。

覆盖从 Octop `infra/agents/experts/` 搬来的这层机制：
- 模板库里的 `experts.json` 解析；
- 创建 Agent 时欢迎语 / 快捷提示落到 Agent 行；
- 捆绑技能自动绑定、捆绑子代理连带创建；
- 没有 Agent 的租户按需建默认 Agent。
"""

from __future__ import annotations

import dataclasses
import json

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, Skill
from app.services.agents.catalog import agent_templates, default_agent, expert_meta
from app.services.agents.catalog.tool_packages import PACKAGES
from app.services.skills_catalog.builtin_skills import discover_builtin_skills
from app.services.tooling.office.local import local_catalog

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


def test_expert_packages_only_bind_existing_builtin_skills():
    """专家包绑了不存在的技能时，创建 Agent 只会**跳过绑定并记日志**。

    跳过是刻意的（内置技能有门控，不能让内容库的假设把创建搞失败），
    代价是"专家装上了、技能没带上"会被静默吞掉。所以这里把清单钉死：
    experts.json 里出现的技能名，必须真的有一份内置技能。
    """
    builtin = {item.name for item in discover_builtin_skills()}
    catalog = agent_templates.load_catalog()

    for slug, meta in catalog.experts.items():
        for skill_name in meta.skills:
            assert skill_name in builtin, f"专家 {slug} 绑定了不存在的技能 {skill_name}"


def test_quick_prompts_are_capped():
    raw = {"quick_prompts": [{"title": f"t{i}", "prompt": f"p{i}"} for i in range(50)]}
    meta = expert_meta.parse_expert_meta("x", raw)
    assert meta is not None
    assert len(meta.quick_prompts) == expert_meta.MAX_QUICK_PROMPTS


def test_subagent_requires_name_and_prompt():
    meta = expert_meta.parse_expert_meta(
        "x",
        {
            "subagents": [
                {"name": "有名字没提示词"},
                {"system_prompt": "有提示词没名字"},
                {"name": "好", "system_prompt": "也齐"},
            ]
        },
    )
    assert meta is not None
    assert len(meta.subagents) == 1
    assert meta.subagents[0].name == "好"


def test_expert_tool_contract_is_parsed_and_deduplicated():
    meta = expert_meta.parse_expert_meta("x", {"tools": ["web_fetch", "web_fetch", "web_search"]})
    assert meta is not None
    assert meta.tools == ("web_fetch", "web_search")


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
        children = db.scalars(select(Agent).where(Agent.name.like("智能体指挥家-%"))).all()
    assert len(children) == 2, "捆绑子代理应各创建一行 Agent"
    for child in children:
        assert child.id != parent_id
        assert child.system_prompt
        # 子代理是普通 Agent：模型一样、能被派活。
        assert child.model


def test_bundled_subagents_inherit_capability_bindings(client, echo_tool):
    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={
            "locale": "zh",
            "skill_names": [],
            "secret_names": [],
        },
    )
    assert response.status_code == 201, response.text
    parent = response.json()["agent"]
    client.patch(f"/api/v1/agents/{parent['id']}", json={"tool_names": [echo_tool["name"]]})

    # 模板实例化时的父 Agent 尚未绑定工具，因此直接验证创建函数对已有父配置的复制语义。
    with SessionLocal() as db:
        parent_row = db.get(Agent, parent["id"])
        assert parent_row is not None
        parent_row.tool_names = [echo_tool["name"]]
        parent_row.default_knowledge_base_ids = ["kb-demo"]
        parent_row.sensitivity_cap = "L2"
        specs = agent_templates.get_catalog().experts["agents-orchestrator"].subagents[:1]
        child = agent_templates._create_bundled_subagents(db, parent_row, specs)[0]
        assert child.tool_names == [echo_tool["name"]]
        assert child.default_knowledge_base_ids == ["kb-demo"]
        assert child.sensitivity_cap == "L2"


def test_bundled_subagent_names_do_not_collide(client):
    """同名模板建两次，第二批子代理的名字要自动避开撞名。"""
    for _ in range(2):
        response = client.post(
            "/api/v1/agent-templates/agents-orchestrator/instantiate",
            json={"locale": "zh"},
        )
        assert response.status_code == 201, response.text
    with SessionLocal() as db:
        names = [row.name for row in db.scalars(select(Agent)).all()]
    assert len(names) == len(set(names)), "Agent 名字不该重复"
    # 两次创建 = 2 个主 Agent + 4 个子代理。
    assert len(names) == 6


def test_bundled_skill_is_bound_when_it_exists(client):
    """模板配了捆绑技能，且该技能存在时，创建出的 Agent 自动绑上它。"""
    catalog = agent_templates.load_catalog()
    # 找一个配了捆绑技能、且该技能在本租户存在的模板。
    with SessionLocal() as db:
        existing = {row.name for row in db.scalars(select(Skill.name)).all()}
    candidates = [slug for slug, meta in catalog.experts.items() if meta.skills and set(meta.skills) <= existing]
    if not candidates:
        pytest.skip("当前环境没有模板配的捆绑技能，跳过")

    slug = candidates[0]
    expected = list(catalog.experts[slug].skills)
    response = client.post(
        f"/api/v1/agent-templates/{slug}/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    assert expected == response.json()["agent"]["skill_names"]


def test_expert_tool_contract_is_bound_to_agent(client):
    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["agent"]["tool_names"] == ["agent_list", "spawn_subagent"]


def test_missing_bundled_skill_does_not_block_creation(client, monkeypatch):
    """捆绑技能不存在时跳过绑定，但创建必须成功。"""
    slug = "agents-orchestrator"
    original = agent_templates.get_catalog()

    # ExpertMeta 是 frozen dataclass，改不了字段——换成替换整个目录条目。
    meta = original.experts[slug]
    patched = dataclasses.replace(meta, skills=("__definitely_missing_skill__",))
    monkeypatch.setitem(original.experts, slug, patched)
    # 模板对象在加载时就持有了 expert 引用，得一起换掉。
    for locales in original.templates.values():
        template = locales.get(slug)
        if template is not None:
            monkeypatch.setattr(template, "expert", patched, raising=False)

    response = client.post(
        f"/api/v1/agent-templates/{slug}/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    assert "__definitely_missing_skill__" not in response.json()["agent"]["skill_names"]


# ---------------------------------------------------------------------------
# 默认 Agent
# ---------------------------------------------------------------------------


def test_default_agent_created_when_tenant_has_none(client):
    response = client.get("/api/v1/agents", params={"ensure_default": "true"})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 3, "默认协调者应连带创建两个可派活的子代理"
    parent = next(item for item in items if item["name"] == default_agent.DEFAULT_AGENT_NAME)
    assert parent["system_prompt"]
    assert {item["name"] for item in items if item["id"] != parent["id"]} == {
        "我的助理-需求拆解员",
        "我的助理-风险审查员",
    }


def test_default_agent_not_created_twice(client):
    client.get("/api/v1/agents", params={"ensure_default": "true"})
    client.get("/api/v1/agents", params={"ensure_default": "true"})
    with SessionLocal() as db:
        agents = db.scalars(select(Agent)).all()
    assert len(agents) == 3, "默认 Agent 与捆绑子代理都不该被重复创建"


def test_default_agent_not_created_when_tenant_has_agents(client):
    with SessionLocal() as db:
        db.add(Agent(name="手建的", system_prompt="x", model="m"))
        db.commit()
    client.get("/api/v1/agents", params={"ensure_default": "true"})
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
    response = client.get("/api/v1/agents", params={"ensure_default": "true"})
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_default_agent_not_created_without_explicit_flag(client):
    """不传 ensure_default 就不建——列表接口不该隐式创建资源。"""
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


OCTOP_EXPERT_SLUGS = (
    # 第一批：Octop 的通用专家与运维工程师，中英各一份。
    "general-expert",
    "ops-engineer",
    # 第二批：Octop 专家库（d509b171）整批搬来的角色，只有中文内容。
    "code-review-expert",
    "backend-engineer",
    "frontend-engineer",
    "fullstack-engineer",
    "database-engineer",
    "devops-sre-engineer",
    "performance-engineer",
    "security-engineer",
    "software-architect",
    "software-test-engineer",
    "android-developer",
    "desktop-client-engineer",
    "website-replication-expert",
    "technology-research",
    "english-expert",
    "novel-writing-expert",
    "historical-fiction-novelist",
    "publishing-fiction-proofreader",
    "biology-genetics-expert",
    "visio-expert",
)


def test_octop_default_experts_are_ported():
    """从 Octop 专家库搬来的角色都要有中文模板，且欢迎语 / 快捷提示 / 任务范例齐备。"""
    catalog = agent_templates.load_catalog()
    for slug in OCTOP_EXPERT_SLUGS:
        zh = catalog.get(slug, locale="zh")
        assert zh is not None, f"缺模板：{slug}"
        assert zh.content, f"正文为空：{slug}"
        assert zh.description, f"缺简介：{slug}"
        meta = zh.expert
        assert meta is not None, f"缺专家元数据：{slug}"
        assert meta.welcome_message, f"缺欢迎语：{slug}"
        assert meta.quick_prompts, f"缺快捷提示：{slug}"
        assert meta.task_examples, f"缺任务范例：{slug}"
    # 前两个是中英双份，其余来自中文库。
    for slug in OCTOP_EXPERT_SLUGS[:2]:
        assert catalog.get(slug, locale="en") is not None, f"缺英文模板：{slug}"


def test_install_defaults_creates_experts_and_is_idempotent(client):
    """一键安装默认专家：装齐、再点一次不重复装。"""
    expected = agent_templates.default_templates(locale="zh")
    assert [item.name for item in expected if item.slug == "document-writer"] == ["Word 专家"]
    assert len(expected) >= 20, "默认专家应包含从 Octop 搬来的整批角色"

    response = client.post("/api/v1/agent-templates/install-defaults", json={"locale": "zh"})
    assert response.status_code == 201, response.text
    created = response.json()["created"]
    assert len(created) == len(expected)
    names = {item["name"] for item in created}
    assert {template.name for template in expected} == names
    # 装出来的就是普通 Agent：有正文、有欢迎语与快捷提示。
    for item in created:
        assert item["system_prompt"]
        assert item["welcome_message"]

    again = client.post("/api/v1/agent-templates/install-defaults", json={"locale": "zh"})
    assert again.status_code == 201, again.text
    body = again.json()
    assert body["created"] == [], "已装过的默认专家不该再建一遍"
    assert set(body["skipped"]) == names


def test_instantiate_ops_engineer_binds_its_skills(client):
    """运维工程师：欢迎语与快捷提示落地，捆绑技能在存在时自动绑上。"""
    names = ("debug", "incident-response", "deploy-checklist")
    for name in names:
        created = client.post(
            "/api/v1/skills",
            json={"name": name, "description": "测试技能", "instructions": f"# {name}"},
        )
        assert created.status_code == 201, created.text
    response = client.post(
        "/api/v1/agent-templates/ops-engineer/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    agent = response.json()["agent"]
    assert agent["welcome_message"]
    assert len(agent["quick_prompts"]) == 6
    assert agent["skill_names"] == list(names)


def test_bundled_skills_of_ported_experts_exist():
    """捆绑技能必须真的在内置技能目录里，否则创建时会被静默跳过。"""
    catalog = agent_templates.load_catalog()
    meta = catalog.experts["ops-engineer"]
    assert meta.skills, "运维工程师应捆绑技能"
    builtin = agent_templates.TEMPLATES_ROOT.parent / "builtin_skills"
    for name in meta.skills:
        assert (builtin / name / "SKILL.md").is_file(), f"捆绑技能不存在：{name}"


@pytest.mark.parametrize("locale", ["zh", "en"])
def test_excel_expert_binds_excel_package_without_granting_directory(client, locale):
    result = client.post("/api/v1/agent-templates/excel-expert/instantiate", json={"locale": locale})
    assert result.status_code == 201, result.text
    agent = result.json()["agent"]
    names = set(agent["tool_names"])
    assert agent["tool_scope"] == "allowlist"
    assert names == {*PACKAGES["office.excel"], "office.exec", "send_file_to_user"}
    assert {"excel.create", "excel.chart", "excel.stack", "excel.lookup", "excel.formula_errors"} <= names
    assert agent["local_directory_access"] == "deny"


@pytest.mark.parametrize("locale", ["zh", "en"])
def test_mindmap_expert(client, locale):
    skill = next(item for item in discover_builtin_skills() if item.name == "mindmap-authoring")
    created = client.post(
        "/api/v1/skills",
        json={"name": skill.name, "description": skill.description, "instructions": skill.instructions},
    )
    assert created.status_code == 201, created.text
    result = client.post("/api/v1/agent-templates/mindmap-expert/instantiate", json={"locale": locale})
    assert result.status_code == 201, result.text
    agent = result.json()["agent"]
    assert "mindmap-authoring" in agent["skill_names"]
    assert set(agent["tool_names"]) == {
        "workspace.managed_write",
        "workspace.managed_deliver",
        "send_file_to_user",
    }
    assert agent["local_directory_access"] == "deny"


def test_existing_excel_expert_requires_directory_and_explicit_tool_access(client, tmp_path, monkeypatch):
    with SessionLocal() as db:
        local_catalog.register(db)
        db.commit()
    result = client.post("/api/v1/agent-templates/excel-expert/instantiate", json={"locale": "zh"})
    agent_id = result.json()["agent"]["id"]
    url = f"/api/v1/agents/{agent_id}"
    old = ["excel.create", "excel.sheets"]
    assert client.patch(url, json={"tool_names": old}).status_code == 200
    readiness = f"{url}/capability-readiness"
    assert "excel.create" not in client.get(readiness).json()["available_tools"]
    config = tmp_path / "grant.json"
    config.write_text(json.dumps({agent_id: str(tmp_path)}), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    response = client.patch(url, json={"local_directory_access": "edit", "refresh_local_directory_grant": True})
    assert response.status_code == 200, response.text
    assert client.get(f"{url}/directory-grant").json() is True
    assert "excel.create" not in client.get(readiness).json()["available_tools"]
    selected = ["excel.create", "excel.chart"]
    response = client.put(f"{url}/tool-access", json={"tools": selected, "effect": "allow"})
    assert response.status_code == 200, response.text
    assert set(client.get(url).json()["tool_names"]) == set(old + selected)
    available = client.get(readiness).json()["available_tools"]
    assert set(selected) <= set(available)
    assert "excel.sheets" not in available
