"""MBTI 人设：档案完整性、渲染、创建 Agent 与测评打分。

这里守的是三件事：

- **档案是完整的**：16 型齐全、代号唯一、维度取值合法——渲染与打分都靠它，
  少一型就是界面上少一格；
- **人设只在创建时生效**：创建出来的是**普通 Agent**（能列出来、存了 v1、
  写了审计），不是一种新的 Agent 种类；
- **打分是确定的**：同一份答案永远得到同一个代号，平局有明确裁决。
"""

from __future__ import annotations

import pytest

from app.api.v1.agents.persona_routes import router as persona_router
from app.core.config import settings
from app.main import app
from app.services.persona import loader, mbti_profiles

# ---------------------------------------------------------------------------
# 路由注册（main.py 由集成方统一注册，这里做个幂等兜底）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def _register_persona_routes(client):
    """把人设路由挂到 app 上。

    `main.py` 由集成方统一注册路由，这里做个**幂等**兜底：
    已经挂过就跳过，免得同一个路由挂两次。
    """
    if not any(getattr(route, "path", None) == "/api/v1/personas" for route in app.routes):
        app.include_router(persona_router)


# ---------------------------------------------------------------------------
# 档案完整性
# ---------------------------------------------------------------------------

_ALL_CODES = {
    "INTJ", "INTP", "ENTJ", "ENTP",
    "INFJ", "INFP", "ENFJ", "ENFP",
    "ISTJ", "ISFJ", "ESTJ", "ESFJ",
    "ISTP", "ISFP", "ESTP", "ESFP",
}  # fmt: skip


def test_sixteen_profiles_are_present():
    profiles = mbti_profiles.get_all_profiles()
    assert len(profiles) == 16
    assert {p.code for p in profiles} == _ALL_CODES


def test_profile_codes_are_unique():
    codes = [p.code for p in mbti_profiles.get_all_profiles()]
    assert len(codes) == len(set(codes))


def test_get_profile_is_case_insensitive():
    assert mbti_profiles.get_profile("intj") is not None
    assert mbti_profiles.get_profile("INTJ").code == "INTJ"
    assert mbti_profiles.get_profile("NOPE") is None


def test_every_profile_has_names_and_behaviors():
    for profile in mbti_profiles.get_all_profiles():
        assert profile.name_zh
        assert profile.name_en
        assert profile.nickname_zh
        assert profile.summary_zh
        assert profile.summary_en
        assert profile.descriptors_zh
        assert profile.color.startswith("#")
        assert profile.symbol
        # 行为映射：6 个英文串 + 6 个中文串
        behavior = profile.behavior
        assert behavior.answer_style and behavior.casual_chat and behavior.conflict
        assert behavior.creativity and behavior.emotion and behavior.planning
        assert behavior.answer_style_zh and behavior.casual_chat_zh
        assert behavior.conflict_zh and behavior.creativity_zh
        assert behavior.emotion_zh and behavior.planning_zh


@pytest.mark.parametrize("dimension", ["ei", "sn", "tf", "jp"])
def test_dimensions_are_valid_pole_and_percentage(dimension):
    """每个维度都是 `[极点字母, 百分比]`，百分比落在 50-85。"""
    for profile in mbti_profiles.get_all_profiles():
        pole, percent = getattr(profile.dimensions, dimension)
        assert pole in {"E", "I", "S", "N", "T", "F", "J", "P"}
        assert 50 <= percent <= 85


def test_dimension_poles_match_the_type_code():
    """档案里的主导极点要和代号一致（INTJ 就是 I/N/T/J）。"""
    for profile in mbti_profiles.get_all_profiles():
        code = profile.code
        assert profile.dimensions.ei[0] == code[0]
        assert profile.dimensions.sn[0] == code[1]
        assert profile.dimensions.tf[0] == code[2]
        assert profile.dimensions.jp[0] == code[3]


# ---------------------------------------------------------------------------
# 题库
# ---------------------------------------------------------------------------


def test_questions_cover_all_dimensions():
    questions = mbti_profiles.get_questions()
    assert len(questions) == 28
    assert len({q.id for q in questions}) == 28
    counts: dict[str, int] = {}
    for question in questions:
        counts[question.dimension] = counts.get(question.dimension, 0) + 1
        assert question.question_zh and question.question_en
        assert question.option_a_zh and question.option_b_zh
        assert question.option_a_en and question.option_b_en
    assert counts == {"EI": 7, "SN": 7, "TF": 7, "JP": 7}


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def test_render_contains_name_and_chinese_behaviors():
    profile = mbti_profiles.get_profile("INTJ")
    text = loader.render_persona_template(profile)
    assert "INTJ" in text
    assert profile.name_zh in text
    assert profile.behavior.answer_style_zh in text
    assert profile.behavior.planning_zh in text
    # 占位符留给运行时填
    assert "{agent_name}" in text
    assert "{custom}" in text


def test_render_replaces_placeholders():
    text = loader.PersonaLoader().render(
        mbti="ENFP",
        agent_name="小太阳",
        user_display="关山月",
        custom="额外要求：先给结论。",
    )
    assert "小太阳" in text
    assert "关山月" in text
    assert "额外要求：先给结论。" in text
    # 不能留下未替换的占位符
    assert "{agent_name}" not in text
    assert "{user_display}" not in text
    assert "{custom}" not in text


def test_render_survives_braces_in_custom_text():
    """正文里带花括号不能把渲染炸掉（所以不用 str.format）。"""
    text = loader.PersonaLoader().render(
        mbti="INTJ",
        agent_name="测试 {Agent}",
        user_display="用户",
        custom="请用 {code} 占位符风格回答",
    )
    assert "测试 {Agent}" in text
    assert "请用 {code} 占位符风格回答" in text


def test_unknown_persona_is_404():
    with pytest.raises(Exception) as excinfo:
        loader.require_profile("ZZZZ")
    assert getattr(excinfo.value, "status_code", None) == 404


# ---------------------------------------------------------------------------
# API：列表 / 详情 / 预览 / 404
# ---------------------------------------------------------------------------


def test_list_personas_endpoint(client):
    response = client.get("/api/v1/personas")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 16
    assert len(body["personas"]) == 16
    first = body["personas"][0]
    assert first["code"] == "INTJ"
    assert first["name_zh"]
    assert len(first["dimensions"]["ei"]) == 2
    assert first["dimensions"]["ei"][1] >= 50
    assert first["behavior"]["answer_style_zh"]


def test_get_persona_detail_endpoint(client):
    response = client.get("/api/v1/personas/INTJ")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "INTJ"
    assert body["name_zh"] == "建筑师"
    assert body["color"].startswith("#")


def test_get_unknown_persona_is_404(client):
    response = client.get("/api/v1/personas/ZZZZ")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_preview_endpoint_renders_persona(client):
    response = client.get("/api/v1/personas/INTJ/preview")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "INTJ"
    assert "INTJ" in body["preview"]
    assert "建筑师" in body["preview"]
    # 行为串用中文
    assert mbti_profiles.get_profile("INTJ").behavior.answer_style_zh in body["preview"]
    assert "{custom}" not in body["preview"]


def test_preview_endpoint_accepts_agent_name(client):
    response = client.get("/api/v1/personas/INTJ/preview", params={"agent_name": "我的顾问"})
    assert response.status_code == 200, response.text
    assert "我的顾问" in response.json()["preview"]


def test_preview_unknown_persona_is_404(client):
    response = client.get("/api/v1/personas/ZZZZ/preview")
    assert response.status_code == 404


def test_read_endpoints_require_credentials(client):
    """人设档案也要认证——不带凭据返回 401。"""
    client.headers.pop("Authorization", None)
    response = client.get("/api/v1/personas")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


# ---------------------------------------------------------------------------
# API：按人设创建 Agent
# ---------------------------------------------------------------------------


def test_instantiate_creates_a_real_agent(client):
    response = client.post(
        "/api/v1/personas/INTJ/instantiate",
        json={"name": "我的 INTJ 顾问", "description": "只谈架构"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    agent = body["agent"]
    assert agent["name"] == "我的 INTJ 顾问"
    assert agent["system_prompt"]
    assert body["truncated"] is False
    assert body["system_prompt_max_chars"] == settings.system_prompt_limit

    # 创建出来的是普通的 Agent：列表里能看到
    listed = client.get("/api/v1/agents").json()
    assert agent["id"] in [item["id"] for item in listed["items"]]

    # 存了 v1
    versions = client.get(f"/api/v1/agents/{agent['id']}/versions").json()
    assert len(versions) == 1
    assert versions[0]["version"] == 1


def test_instantiate_uses_persona_as_system_prompt(client):
    response = client.post("/api/v1/personas/INFP/instantiate", json={})
    assert response.status_code == 201, response.text
    prompt = response.json()["agent"]["system_prompt"]
    assert "INFP" in prompt
    assert mbti_profiles.get_profile("INFP").name_zh in prompt
    assert mbti_profiles.get_profile("INFP").behavior.answer_style_zh in prompt


def test_instantiate_keeps_description_in_prompt(client):
    """用户写的描述不能被人设正文盖掉。"""
    response = client.post(
        "/api/v1/personas/ENTJ/instantiate",
        json={"description": "专注增长策略"},
    )
    assert response.status_code == 201, response.text
    agent = response.json()["agent"]
    assert "专注增长策略" in agent["system_prompt"]
    assert agent["description"] == "专注增长策略"


def test_instantiate_is_audited(client):
    client.post("/api/v1/personas/INTJ/instantiate", json={"name": "审计用"})
    logs = client.get("/api/v1/audit-logs", params={"action": "agent.create"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["detail"]["persona"] == "INTJ"


def test_instantiate_requires_permission(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/personas/INTJ/instantiate",
        json={},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_instantiate_with_unknown_skill_is_rejected(client):
    response = client.post(
        "/api/v1/personas/INTJ/instantiate",
        json={"skill_names": ["no-such-skill"]},
    )
    assert response.status_code == 422


def test_instantiate_unknown_persona_is_404(client):
    response = client.post("/api/v1/personas/ZZZZ/instantiate", json={})
    assert response.status_code == 404


def test_instantiate_rejects_too_long_name(client):
    response = client.post("/api/v1/personas/INTJ/instantiate", json={"name": "字" * 121})
    assert response.status_code == 422


def test_instantiate_rejects_too_many_skills(client):
    response = client.post(
        "/api/v1/personas/INTJ/instantiate",
        json={"skill_names": [f"s{i}" for i in range(21)]},
    )
    assert response.status_code == 422


def test_instantiate_truncates_oversized_prompt(client, monkeypatch):
    """正文超上限要截断，并在响应里说明——不能悄悄丢内容。"""
    monkeypatch.setattr(settings, "agent_system_prompt_max_chars", 200)
    response = client.post("/api/v1/personas/INTJ/instantiate", json={})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["truncated"] is True
    assert len(body["agent"]["system_prompt"]) <= 200
    assert "已截断" in body["agent"]["system_prompt"]
    assert body["system_prompt_max_chars"] == 200


# ---------------------------------------------------------------------------
# 测评
# ---------------------------------------------------------------------------


def test_questions_endpoint(client):
    response = client.get("/api/v1/personas/test/questions")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 28
    assert len(body["questions"]) == 28
    first = body["questions"][0]
    assert first["id"] == 1
    assert first["question_zh"] and first["question_en"]
    assert first["option_a_zh"] and first["option_b_en"]


def test_all_a_answers_give_a_deterministic_code(client):
    answers = {str(i): "A" for i in range(1, 29)}
    response = client.post("/api/v1/personas/test/score", json={"answers": answers})
    assert response.status_code == 200, response.text
    body = response.json()
    # 全选 A = 每个维度的 A 极 = E/S/T/J
    assert body["code"] == "ESTJ"
    assert body["profile"]["code"] == "ESTJ"
    assert body["dimensions"]["ei"][0] == "E"
    assert body["dimensions"]["jp"][0] == "J"

    # 再打一次必须是同一个结果
    again = client.post("/api/v1/personas/test/score", json={"answers": answers})
    assert again.json()["code"] == body["code"]


def test_all_b_answers_give_a_deterministic_code(client):
    answers = {str(i): "B" for i in range(1, 29)}
    response = client.post("/api/v1/personas/test/score", json={"answers": answers})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "INFP"
    assert body["dimensions"]["ei"][0] == "I"
    assert body["dimensions"]["jp"][0] == "P"


def test_score_rejects_unknown_question_id(client):
    response = client.post(
        "/api/v1/personas/test/score",
        json={"answers": {"99": "A"}},
    )
    assert response.status_code == 422


def test_score_rejects_invalid_option(client):
    response = client.post(
        "/api/v1/personas/test/score",
        json={"answers": {"1": "C"}},
    )
    assert response.status_code == 422


def test_score_tie_breaks_toward_the_first_pole():
    """平局取题序在前的一极：EI 维度上 A 极是 E。"""
    answers = {"1": "A", "2": "B"}
    code, details = loader.score_answers(answers)
    assert details["EI"][0] == "E"
    # 没答的维度也走同一条规则（票数 0:0 → 取前一极）
    assert details["SN"][0] == "S"
    assert details["TF"][0] == "T"
    assert details["JP"][0] == "J"
    assert code == "ESTJ"
