"""`cronjob.*` 工具：模型自己排定时任务。

两个重点：
1. **作用域**：只能看/改当前 Agent 的任务——模型没有 agent_id 参数可用；
2. **默认放行只到 list**：创建/修改/删除会持续产生运行成本，必须显式授权。
"""

from __future__ import annotations

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import CronJob
from app.services.tooling.builtin.cron import (
    CRON_CREATE_TOOL,
    CRON_DELETE_TOOL,
    CRON_LIST_TOOL,
    CRON_UPDATE_TOOL,
    ensure_cron_tools,
    run_cron_tool,
)
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS


def _create(db, agent_id: str, name: str = "每日巡检") -> dict:
    result = run_cron_tool(
        db,
        CRON_CREATE_TOOL,
        {"name": name, "prompt": "检查站点是否可访问", "schedule": "0 9 * * *"},
        agent_id=agent_id,
        conversation_id=None,
    )
    return result["job"]


def test_create_job_persists_for_current_agent(client, agent):
    with SessionLocal() as db:
        job = _create(db, agent["id"])

    with SessionLocal() as db:
        row = db.get(CronJob, job["id"])
        assert row is not None
        assert row.agent_id == agent["id"]
        assert row.schedule == "0 9 * * *"
        assert row.next_run_at is not None


def test_create_rejects_invalid_schedule(client, agent):
    with SessionLocal() as db, pytest.raises(AppError) as caught:
        run_cron_tool(
            db,
            CRON_CREATE_TOOL,
            {"prompt": "x", "schedule": "not a cron"},
            agent_id=agent["id"],
            conversation_id=None,
        )

    assert caught.value.status_code == 422
    assert "cron" in caught.value.message


def test_list_only_shows_own_jobs(client, agent):
    other = client.post("/api/v1/agents", json={"name": "别的 Agent"}).json()
    with SessionLocal() as db:
        _create(db, agent["id"], name="我的任务")
        _create(db, other["id"], name="别人的任务")

        result = run_cron_tool(db, CRON_LIST_TOOL, {}, agent_id=agent["id"], conversation_id=None)

    assert [job["name"] for job in result["jobs"]] == ["我的任务"]
    assert result["total"] == 1


def test_update_other_agents_job_is_not_found(client, agent):
    other = client.post("/api/v1/agents", json={"name": "别的 Agent"}).json()
    with SessionLocal() as db:
        job = _create(db, other["id"], name="别人的任务")

        with pytest.raises(AppError) as caught:
            run_cron_tool(
                db,
                CRON_UPDATE_TOOL,
                {"job_id": job["id"], "enabled": False},
                agent_id=agent["id"],
                conversation_id=None,
            )

    assert caught.value.status_code == 404
    with SessionLocal() as db:
        assert db.get(CronJob, job["id"]).enabled is True


def test_update_and_delete_own_job(client, agent):
    with SessionLocal() as db:
        job = _create(db, agent["id"])

        updated = run_cron_tool(
            db,
            CRON_UPDATE_TOOL,
            {"job_id": job["id"], "schedule": "30 8 * * 1", "enabled": False},
            agent_id=agent["id"],
            conversation_id=None,
        )
        assert updated["job"]["schedule"] == "30 8 * * 1"
        assert updated["job"]["enabled"] is False

        run_cron_tool(
            db,
            CRON_DELETE_TOOL,
            {"job_id": job["id"]},
            agent_id=agent["id"],
            conversation_id=None,
        )

    with SessionLocal() as db:
        assert db.get(CronJob, job["id"]) is None


def test_cron_tools_register_once(client):
    with SessionLocal() as db:
        assert set(ensure_cron_tools(db)) == {
            CRON_LIST_TOOL,
            CRON_CREATE_TOOL,
            CRON_UPDATE_TOOL,
            CRON_DELETE_TOOL,
        }
        db.commit()
    with SessionLocal() as db:
        assert ensure_cron_tools(db) == []


def test_only_list_is_default_allowed():
    assert CRON_LIST_TOOL in DEFAULT_ALLOWED_TOOLS
    assert CRON_CREATE_TOOL not in DEFAULT_ALLOWED_TOOLS
    assert CRON_UPDATE_TOOL not in DEFAULT_ALLOWED_TOOLS
    assert CRON_DELETE_TOOL not in DEFAULT_ALLOWED_TOOLS
