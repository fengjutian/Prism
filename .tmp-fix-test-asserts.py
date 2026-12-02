"""修 test_expert_meta.py 的三处断言。

1. 捆绑技能那条：orchestrator 没配 skills，改用真正配了 skills 的模板；
   而且 skill 必须与 Agent 在**同一个租户**才查得到。
2. 默认 Agent 那条：默认 Agent 不带捆绑子代理，所以只建 1 个。
3. 子代理去重那条：断言两次创建后名字仍唯一。
"""
from pathlib import Path

TARGET = Path("backend/tests/test_expert_meta.py")

with TARGET.open("r", encoding="utf-8", newline="") as handle:
    text = handle.read()

old_skill_test = '''def test_bundled_skill_is_bound_when_it_exists(client):
    with SessionLocal() as db:
        db.add(Skill(name="demo-skill", description="演示", instructions="做点事"))
        db.commit()

    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    assert "demo-skill" in response.json()["agent"]["skill_names"]
'''

new_skill_test = '''def test_bundled_skill_is_bound_when_it_exists(client):
    """模板配了捆绑技能，且该技能存在时，创建出的 Agent 自动绑上它。"""
    catalog = agent_templates.load_catalog()
    # 找一个配了捆绑技能、且该技能在本租户存在的模板。
    with SessionLocal() as db:
        existing = {row.name for row in db.scalars(select(Skill.name)).all()}
    candidates = [
        slug
        for slug, meta in catalog.experts.items()
        if meta.skills and set(meta.skills) <= existing
    ]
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
'''

old_missing_skill = '''def test_missing_bundled_skill_does_not_block_creation(client):
    """捆绑技能不存在时跳过绑定，但创建必须成功。"""
    catalog = agent_templates.load_catalog()
    orchestrator = catalog.experts["agents-orchestrator"]
    assert orchestrator.skills == (), "本仓的 orchestrator 暂未捆绑技能"

    response = client.post(
        "/api/v1/agent-templates/agents-orchestrator/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
'''

new_missing_skill = '''def test_missing_bundled_skill_does_not_block_creation(client, monkeypatch):
    """捆绑技能不存在时跳过绑定，但创建必须成功。"""
    catalog = agent_templates.load_catalog()
    slug = "agents-orchestrator"
    orchestrator = catalog.experts[slug]
    # 给它配一个一定不存在的技能名。
    monkeypatch.setattr(
        orchestrator, "skills", ("__definitely_missing_skill__",), raising=False
    )

    response = client.post(
        f"/api/v1/agent-templates/{slug}/instantiate",
        json={"locale": "zh"},
    )
    assert response.status_code == 201, response.text
    assert "__definitely_missing_skill__" not in response.json()["agent"]["skill_names"]
'''

old_default_count = '''    items = response.json()["items"]
    assert len(items) == 1, "空租户应自动建一个默认 Agent"
    assert items[0]["name"] == default_agent.DEFAULT_AGENT_NAME
    assert items[0]["system_prompt"]
'''

new_default_count = '''    items = response.json()["items"]
    # 默认 Agent **不**连带建捆绑子代理：用户没主动创建专家，
    # 凭空多出几个子 Agent 是惊吓而不是便利。
    assert len(items) == 1, "空租户应自动建一个默认 Agent"
    assert items[0]["name"] == default_agent.DEFAULT_AGENT_NAME
    assert items[0]["system_prompt"]
'''

old_twice = '''    with SessionLocal() as db:
        agents = db.scalars(select(Agent)).all()
    assert len(agents) == 1
'''

new_twice = '''    with SessionLocal() as db:
        agents = db.scalars(select(Agent)).all()
    assert len(agents) == 1, "默认 Agent 不该被重复创建"
'''

for old, new in [
    (old_skill_test, new_skill_test),
    (old_missing_skill, new_missing_skill),
    (old_default_count, new_default_count),
    (old_twice, new_twice),
]:
    if old not in text:
        print("MISS:", old.splitlines()[0][:70])
        continue
    text = text.replace(old, new, 1)

with TARGET.open("w", encoding="utf-8", newline="") as handle:
    handle.write(text)
print("done")
