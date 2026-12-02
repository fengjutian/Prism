"""修 test_expert_meta.py：默认 Agent 改成显式参数触发。

列表接口不再隐式建 Agent（GET 不该创建资源，且会破坏「空租户就是空」的隔离语义），
所以测试要显式传 ensure_default=true。
"""
from pathlib import Path

TARGET = Path("backend/tests/test_expert_meta.py")

with TARGET.open("r", encoding="utf-8", newline="") as handle:
    text = handle.read()

replacements = [
    (
        '''    response = client.get("/api/v1/agents")
    assert response.status_code == 200, response.text
    items = response.json()["items"]''',
        '''    response = client.get("/api/v1/agents", params={"ensure_default": "true"})
    assert response.status_code == 200, response.text
    items = response.json()["items"]''',
    ),
    (
        '''    client.get("/api/v1/agents")
    client.get("/api/v1/agents")''',
        '''    client.get("/api/v1/agents", params={"ensure_default": "true"})
    client.get("/api/v1/agents", params={"ensure_default": "true"})''',
    ),
    (
        '''    client.get("/api/v1/agents")
    names = {row.name for row in db.scalars(select(Agent)).all()}''',
        '''    client.get("/api/v1/agents", params={"ensure_default": "true"})
    names = {row.name for row in db.scalars(select(Agent)).all()}''',
    ),
    (
        '''    response = client.get("/api/v1/agents")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []''',
        '''    response = client.get("/api/v1/agents", params={"ensure_default": "true"})
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []''',
    ),
]

for old, new in replacements:
    if old not in text:
        print("MISS:", old.splitlines()[0][:70])
        continue
    text = text.replace(old, new, 1)

# 补一条：不传参数就不建。
extra = '''

def test_default_agent_not_created_without_explicit_flag(client):
    """不传 ensure_default 就不建——列表接口不该隐式创建资源。"""
    response = client.get("/api/v1/agents")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
'''

marker = "\n\n# ---------------------------------------------------------------------------\n# 接口暴露"
if marker in text:
    text = text.replace(marker, extra + marker, 1)
else:
    print("MISS marker")

with TARGET.open("w", encoding="utf-8", newline="") as handle:
    handle.write(text)
print("done")
