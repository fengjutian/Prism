"""M5：模型可见的记忆工具（memory_search / memory_save）。"""

from app.db.session import SessionLocal
from app.services.memory_store.tools import (
    MEMORY_GET_TOOL,
    MEMORY_SEARCH_TOOL,
    ensure_memory_tools,
    run_memory_tool,
)


def test_agent_saves_memory_through_tool_call(client, agent, conversation):
    # 注册表在测试里是空的（clean_tables 每个用例前会清空 tool_definitions），
    # 工具没注册 = 模型这一轮看不到它 = 调用被拒。先按平台播种的方式注册一次。
    with SessionLocal() as db:
        ensure_memory_tools(db)
        db.commit()

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": 'CALL:memory_save {"content": "发布前必须跑一遍全量测试"}'},
    )
    assert response.status_code == 200, response.text

    names = {tool["name"] for tool in client.get("/api/v1/tools").json()["items"]}
    assert {"memory_search", "memory_save"} <= names

    page = client.get("/api/v1/memories").json()
    assert any("全量测试" in item["content"] for item in page["items"])

    logs = client.get("/api/v1/audit-logs", params={"action": "memory.tool.save"}).json()
    assert logs["total"] == 1


def test_search_tool_returns_hits(client, agent):
    client.post(
        "/api/v1/memories",
        json={"content": "项目统一使用深色主题", "agent_id": agent["id"]},
    )
    with SessionLocal() as db:
        result = __import__("asyncio").run(
            run_memory_tool(MEMORY_SEARCH_TOOL, {"query": "深色主题"}, db=db, agent_id=agent["id"])
        )
    assert result["count"] >= 1
    assert any("深色主题" in item["content"] for item in result["items"])


def test_memory_tools_are_flagged_default_allowed(client, agent, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": 'CALL:memory_save {"content": "默认放行标记"}'},
    )
    flags = {tool["name"]: tool["default_allowed"] for tool in client.get("/api/v1/tools").json()["items"]}
    assert flags.get("memory_search") is True
    assert flags.get("memory_get") is True
    assert flags.get("memory_save") is True


def test_memory_get_returns_full_item(client, agent):
    client.post(
        "/api/v1/memories",
        json={"content": "发布窗口固定在周二凌晨", "agent_id": agent["id"]},
    )
    with SessionLocal() as db:
        found = __import__("asyncio").run(
            run_memory_tool(MEMORY_SEARCH_TOOL, {"query": "发布窗口"}, db=db, agent_id=agent["id"])
        )
        memory_id = found["items"][0]["id"]
        got = __import__("asyncio").run(
            run_memory_tool(MEMORY_GET_TOOL, {"id": memory_id}, db=db, agent_id=agent["id"])
        )

    assert got["id"] == memory_id
    assert "发布窗口" in got["content"]
    assert "hint" in got


def test_memory_get_unknown_id_returns_error(client, agent):
    with SessionLocal() as db:
        got = __import__("asyncio").run(
            run_memory_tool(MEMORY_GET_TOOL, {"id": "does-not-exist"}, db=db, agent_id=agent["id"])
        )

    assert "error" in got
    assert "memory_search" in got["hint"]
