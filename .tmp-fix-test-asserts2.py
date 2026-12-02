"""修两处测试：frozen dataclass 不能 monkeypatch 属性；子代理去重断言要对。"""
from pathlib import Path

TARGET = Path("backend/tests/test_expert_meta.py")

with TARGET.open("r", encoding="utf-8", newline="") as handle:
    text = handle.read()

old_missing = '''def test_missing_bundled_skill_does_not_block_creation(client, monkeypatch):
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

new_missing = '''def test_missing_bundled_skill_does_not_block_creation(client, monkeypatch):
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
'''

old_collision = '''def test_bundled_subagent_names_do_not_collide(client):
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
'''

new_collision = '''def test_bundled_subagent_names_do_not_collide(client):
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
'''

for old, new in [(old_missing, new_missing), (old_collision, new_collision)]:
    if old not in text:
        print("MISS:", old.splitlines()[0][:70])
        continue
    text = text.replace(old, new, 1)

text = text.replace(
    "from __future__ import annotations\n\nimport json",
    "from __future__ import annotations\n\nimport dataclasses\nimport json",
    1,
)

with TARGET.open("w", encoding="utf-8", newline="") as handle:
    handle.write(text)
print("done")
