"""Agent 模板：目录浏览与按模板创建 Agent。"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.services.agents.catalog import agent_templates

# ---------------------------------------------------------------------------
# 目录内容
# ---------------------------------------------------------------------------


def test_catalog_loads_bundled_templates():
    catalog = agent_templates.load_catalog()
    # 上游库 293 个角色，另有 6 个中英双语企业任务角色。
    assert len(catalog.templates) == 299
    assert len(catalog.list_templates(locale="zh")) == 299
    assert len(catalog.list_templates(locale="en")) == 225
    for locale, name in (("zh", "Excel 专家"), ("en", "Excel Expert")):
        excel = catalog.get("excel-expert", locale=locale)
        assert excel is not None and excel.name == name
        assert excel.expert is not None and "excel.create" in excel.expert.tools


def test_locale_does_not_fall_back_to_another_language():
    """没有中文版的角色，在中文列表里就不出现（上游约定如此）。"""
    catalog = agent_templates.load_catalog()
    zh = {item.slug for item in catalog.list_templates(locale="zh")}
    en = {item.slug for item in catalog.list_templates(locale="en")}
    assert len(zh - en) == 74
    assert len(en - zh) == 0


def test_same_slug_pairs_translated_versions():
    catalog = agent_templates.load_catalog()
    zh = catalog.get("academic-anthropologist", locale="zh")
    en = catalog.get("academic-anthropologist", locale="en")
    assert zh is not None and en is not None
    assert zh.slug == en.slug
    # 同一个角色，不同语言的名字与正文
    assert zh.name != en.name
    assert zh.content != en.content


def test_divisions_come_from_divisions_json():
    catalog = agent_templates.load_catalog()
    divisions = {item.id for item in catalog.list_divisions(locale="zh")}
    assert "engineering" in divisions
    assert "marketing" in divisions
    # 磁盘上的目录必须都有元数据，否则分类在界面上没有名字
    on_disk = {item.division for item in catalog.list_templates(locale="zh")}
    assert on_disk <= divisions


def test_every_template_has_name_description_and_body():
    for template in agent_templates.load_catalog().list_templates(locale="zh"):
        assert template.name
        assert template.description
        assert len(template.content) > 100


def test_filter_by_division_and_query():
    catalog = agent_templates.load_catalog()
    engineering = catalog.list_templates(locale="zh", division="engineering")
    assert engineering
    assert all(item.division == "engineering" for item in engineering)

    hits = catalog.list_templates(locale="zh", query="架构")
    assert hits
    assert all("架构" in item.name or "架构" in item.description or "架构" in item.slug for item in hits)


def test_normalize_locale_folds_variants():
    assert agent_templates.normalize_locale("zh-CN") == "zh"
    assert agent_templates.normalize_locale("en_US") == "en"
    assert agent_templates.normalize_locale("") == "zh"
    assert agent_templates.normalize_locale("fr") == "zh"


# ---------------------------------------------------------------------------
# 文件头解析
# ---------------------------------------------------------------------------


def test_parse_agent_markdown_splits_header_and_body():
    metadata, body = agent_templates.parse_agent_markdown(
        "---\nname: 架构师\ndescription: 写代码\ncolor: blue\n---\n\n正文在这里\n"
    )
    assert metadata["name"] == "架构师"
    assert metadata["color"] == "blue"
    assert body == "正文在这里"


@pytest.mark.parametrize(
    "text",
    [
        "没有文件头",
        "---\nname: x\n",  # 缺收尾
        "---\n- a\n- b\n---\n正文",  # 文件头不是映射
    ],
)
def test_parse_agent_markdown_rejects_broken_files(text):
    with pytest.raises(ValueError):
        agent_templates.parse_agent_markdown(text)


# ---------------------------------------------------------------------------
# 截断
# ---------------------------------------------------------------------------


def test_long_template_is_truncated_to_the_prompt_limit(monkeypatch):
    """上限是**当前配置**算出来的，不是写死的常量。"""
    monkeypatch.setattr(settings, "agent_system_prompt_max_chars", 1000)
    body = "字" * 30_000
    prompt, truncated = agent_templates.truncate_prompt(body)
    assert truncated is True
    assert len(prompt) <= 1000
    assert "已截断" in prompt


def test_no_template_is_truncated_at_the_default_limit():
    """默认上限下不该有模板需要截断。

    放宽上限就是为了让这批角色模板原样落地；哪天又出现超长的正文，
    这条测试会红——那时该调上限，而不是默默丢内容。
    """
    catalog = agent_templates.load_catalog()
    limit = agent_templates.system_prompt_limit()
    oversized = [
        f"{slug}/{locale}"
        for slug, per_locale in catalog.templates.items()
        for locale, item in per_locale.items()
        if len(item.content) > limit
    ]
    assert oversized == []


def test_short_template_is_kept_verbatim():
    prompt, truncated = agent_templates.truncate_prompt("短正文")
    assert truncated is False
    assert prompt == "短正文"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_list_templates_endpoint(client):
    response = client.get("/api/v1/agent-templates", params={"locale": "zh"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["locale"] == "zh"
    assert body["total"] == 299
    assert len(body["templates"]) == 299
    assert body["divisions"]
    first = body["templates"][0]
    assert first["slug"] and first["name"]
    # 列表项不含正文
    assert "content" not in first


def test_list_templates_filters(client):
    response = client.get("/api/v1/agent-templates", params={"locale": "en", "division": "engineering"})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == len(body["templates"])
    assert all(item["division"] == "engineering" for item in body["templates"])


def test_get_template_detail_returns_body(client):
    response = client.get("/api/v1/agent-templates/academic-anthropologist")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["slug"] == "academic-anthropologist"
    assert len(body["content"]) > 100


def test_unknown_template_is_404(client):
    response = client.get("/api/v1/agent-templates/no-such-role")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_instantiate_creates_a_real_agent(client):
    response = client.post(
        "/api/v1/agent-templates/academic-anthropologist/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    agent = body["agent"]
    assert agent["name"]
    assert agent["system_prompt"]
    assert body["truncated"] is False

    # 创建出来的是普通的 Agent：列表里能看到
    listed = client.get("/api/v1/agents").json()
    assert agent["id"] in [item["id"] for item in listed["items"]]

    # 并且存了 v1（版本序列要完整）
    versions = client.get(f"/api/v1/agents/{agent['id']}/versions").json()
    assert len(versions) == 1
    assert versions[0]["version"] == 1


def test_instantiate_can_override_name_and_model(client):
    response = client.post(
        "/api/v1/agent-templates/academic-anthropologist/instantiate",
        json={"locale": "zh", "name": "我的历史学家", "model": "some-model"},
    )
    assert response.status_code == 201, response.text
    agent = response.json()["agent"]
    assert agent["name"] == "我的历史学家"
    assert agent["model"] == "some-model"


def test_instantiate_reports_truncation(client, monkeypatch):
    """正文超上限的模板要截断，并在响应里说明——不能悄悄丢内容。"""
    # 默认上限下这批模板都装得下；调小上限才能走到截断那条路径。
    monkeypatch.setattr(settings, "agent_system_prompt_max_chars", 1000)
    catalog = agent_templates.load_catalog()
    oversized = next(item for item in catalog.list_templates(locale="en") if len(item.content) > 1000)
    response = client.post(f"/api/v1/agent-templates/{oversized.slug}/instantiate", json={"locale": "en"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["truncated"] is True
    assert len(body["agent"]["system_prompt"]) <= 1000
    # 响应里带上这次用的上限：界面把「截断到多少字符」直接说清楚。
    assert body["system_prompt_max_chars"] == 1000


def test_instantiate_is_audited(client):
    client.post(
        "/api/v1/agent-templates/academic-anthropologist/instantiate",
        json={"locale": "zh"},
    )
    logs = client.get("/api/v1/audit-logs", params={"action": "agent.create"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["detail"]["template"] == "academic-anthropologist"


def test_instantiate_requires_permission(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/agent-templates/academic-anthropologist/instantiate",
        json={"locale": "zh"},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_instantiate_with_unknown_skill_is_rejected(client):
    response = client.post(
        "/api/v1/agent-templates/academic-anthropologist/instantiate",
        json={"locale": "zh", "skill_names": ["no-such-skill"]},
    )
    assert response.status_code == 422
