"""把 test_expert_meta.py 的 `db` 夹具换成 SessionLocal（本仓没有 db 夹具）。"""
from pathlib import Path

TARGET = Path("backend/tests/test_expert_meta.py")

with TARGET.open("r", encoding="utf-8", newline="") as handle:
    text = handle.read()

replacements = [
    (
        "from app.models.entities import Agent, Skill",
        "from app.db.session import SessionLocal\nfrom app.models.entities import Agent, Skill",
    ),
    (
        "def test_instantiate_creates_bundled_subagents(client, db):",
        "def test_instantiate_creates_bundled_subagents(client):",
    ),
    (
        "    children = db.scalars(\n"
        "        select(Agent).where(Agent.name.like(\"智能体指挥家-%\"))\n"
        "    ).all()",
        "    with SessionLocal() as db:\n"
        "        children = db.scalars(\n"
        "            select(Agent).where(Agent.name.like(\"智能体指挥家-%\"))\n"
        "        ).all()",
    ),
    (
        "def test_bundled_subagent_names_do_not_collide(client, db):",
        "def test_bundled_subagent_names_do_not_collide(client):",
    ),
    (
        "    names = [row.name for row in db.scalars(select(Agent)).all()]",
        "    with SessionLocal() as db:\n"
        "        names = [row.name for row in db.scalars(select(Agent)).all()]",
    ),
    (
        "def test_bundled_skill_is_bound_when_it_exists(client, db):",
        "def test_bundled_skill_is_bound_when_it_exists(client):",
    ),
    (
        "    db.add(Skill(name=\"demo-skill\", description=\"演示\", instructions=\"做点事\"))\n"
        "    db.commit()",
        "    with SessionLocal() as db:\n"
        "        db.add(Skill(name=\"demo-skill\", description=\"演示\", instructions=\"做点事\"))\n"
        "        db.commit()",
    ),
    (
        "def test_missing_bundled_skill_does_not_block_creation(client, db):",
        "def test_missing_bundled_skill_does_not_block_creation(client):",
    ),
    (
        "def test_default_agent_created_when_tenant_has_none(client, db):",
        "def test_default_agent_created_when_tenant_has_none(client):",
    ),
    (
        "def test_default_agent_not_created_twice(client, db):",
        "def test_default_agent_not_created_twice(client):",
    ),
    (
        "    agents = db.scalars(select(Agent)).all()",
        "    with SessionLocal() as db:\n"
        "        agents = db.scalars(select(Agent)).all()",
    ),
    (
        "def test_default_agent_not_created_when_tenant_has_agents(client, db):",
        "def test_default_agent_not_created_when_tenant_has_agents(client):",
    ),
    (
        "    db.add(Agent(name=\"手建的\", system_prompt=\"x\", model=\"m\"))\n"
        "    db.commit()",
        "    with SessionLocal() as db:\n"
        "        db.add(Agent(name=\"手建的\", system_prompt=\"x\", model=\"m\"))\n"
        "        db.commit()",
    ),
    (
        "    names = {row.name for row in db.scalars(select(Agent)).all()}",
        "    with SessionLocal() as db:\n"
        "        names = {row.name for row in db.scalars(select(Agent)).all()}",
    ),
    (
        "def test_default_agent_creation_failure_does_not_block_listing(client, db, monkeypatch):",
        "def test_default_agent_creation_failure_does_not_block_listing(client, monkeypatch):",
    ),
]

for old, new in replacements:
    if old not in text:
        print("MISS:", old.splitlines()[0][:70])
        continue
    text = text.replace(old, new, 1)

with TARGET.open("w", encoding="utf-8", newline="") as handle:
    handle.write(text)
print("done")
