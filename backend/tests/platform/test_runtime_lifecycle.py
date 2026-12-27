import asyncio
from types import SimpleNamespace

from app import runtime_lifecycle


def test_maintenance_and_session_tasks_follow_process_role(monkeypatch):
    monkeypatch.setattr(
        runtime_lifecycle,
        "settings",
        SimpleNamespace(
            cron_enabled=True,
            knowledge_index_enabled=False,
            knowledge_graph_enabled=False,
            quota_enabled=False,
            audit_anchor_enabled=False,
            approval_sweep_enabled=False,
            semantic_cache_sweep_enabled=False,
            workflow_delay_sweep_enabled=False,
            backup_schedule_enabled=False,
            retention_sweep_enabled=False,
            network_event_retention_days=0,
            model_download_worker_enabled=False,
            executor_job_worker_enabled=False,
            terminal_sessions_enabled=True,
        ),
    )
    events = []

    async def run_task(name):
        events.append((name, "started"))
        try:
            await asyncio.Future()
        finally:
            events.append((name, "stopped"))

    monkeypatch.setattr(runtime_lifecycle, "scheduler_loop", lambda: run_task("cron"))
    monkeypatch.setattr(runtime_lifecycle, "proactive_loop", lambda: run_task("proactive"))
    monkeypatch.setattr(runtime_lifecycle, "terminal_session_sweep_loop", lambda: run_task("terminal"))

    async def exercise():
        async with runtime_lifecycle.background_tasks(maintenance=False, sessions=True):
            await asyncio.sleep(0)
            assert events == [("terminal", "started")]
        async with runtime_lifecycle.background_tasks(maintenance=True):
            await asyncio.sleep(0)
            assert events == [
                ("terminal", "started"),
                ("terminal", "stopped"),
                ("cron", "started"),
                ("proactive", "started"),
            ]
        assert ("cron", "stopped") in events
        assert events[-1] == ("proactive", "stopped")

    asyncio.run(exercise())
